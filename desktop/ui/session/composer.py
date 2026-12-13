# --------------------------------------------------------------------------
# Info      :   Keep attachment drafts and full-picture lookups scoped to a single desktop tab.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   The draft retains attachments until dispatch accepts them. Opening a picker is not a send.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import base64
import itertools
from contextlib import contextmanager
from dataclasses import dataclass, field, replace

from core.error.base import WittyError
from core.prompt.attachment import (
    Attachment,
    Rejection,
    admit,
    load_bytes,
    load_path,
    overage,
)
from core.prompt.handoff import carried_attachments
from core.prompt.input import InvalidInput, SubmittedInput
from core.session.input.delivery import InputRefused
from core.session.input.messages import restored_draft
from desktop.localization.messages import message as translate
from desktop.ui.service.errors import AppError, error_text
from desktop.setting.profile import FOLLOW_UPS
from desktop.ui.session.browse import BrowseSession, history_page


def describe_overage(held):
    if not held.over:
        return ""
    kind, params = held.excess()
    return translate("attachment.over." + kind, **params)


def describe_rejections(rejections, *, limit=6):
    lines = []
    for item in rejections[:limit]:
        payload = item.error.to_payload(translate)
        lines.append(
            translate(
                "attachment.rejection",
                name=item.name,
                code=payload["ErrorCode"],
                message=payload["ErrorMsg"],
            )
        )
    if len(rejections) > limit:
        lines.append(translate("attachment.more", count=len(rejections) - limit))
    return "\n".join(lines)


def steer_notice(key, outcome):
    return translate(key, reason=translate(outcome.reason, **outcome.params))


@dataclass
class ComposerDraft:
    attachments: list[Attachment] = field(default_factory=list)

    def select(self, raw, ids):
        return SubmittedInput.select(raw, self.attachments, ids)

    def accepted(self, message: SubmittedInput):
        self.attachments = message.remaining(self.attachments)

    def restore(self, items):
        text, self.attachments = restored_draft(items, self.attachments)
        return text


class ComposerSend:
    """Validate the page request before promoting a saved reader. Do not clear a draft on refusal."""

    def __init__(self, sessions, submission, *, activate, show, changed, restore, notice, closing):
        self._sessions, self._submission, self._activate = sessions, submission, activate
        self._show, self._changed, self._restore, self._notice, self._closing = (
            show,
            changed,
            restore,
            notice,
            closing,
        )

    @staticmethod
    def _over(held):
        return {
            "ok": False,
            "over": {
                "count": held.count,
                "total": held.total,
                "files": held.files,
                "bytes": held.bytes,
                "text": describe_overage(held),
            },
        }

    async def __call__(self, params):
        session = self._sessions.get(params.get("id"))
        if session is None:
            raise AppError("session.closed")
        ids, confirmed, how = (
            params.get("attachmentIds"),
            params.get("confirmOver"),
            params.get("how"),
        )
        if ids is not None and not (isinstance(ids, list) and all(isinstance(i, str) for i in ids)):
            raise AppError("input.attachments.invalid")
        if confirmed is not None and not isinstance(confirmed, bool):
            raise AppError("input.confirmation")
        if how is not None and how not in FOLLOW_UPS:
            raise AppError("input.route")
        raw = params.get("text", "")
        if not isinstance(raw, str):
            raise AppError("input.text")
        shown = False

        @contextmanager
        def preview():
            nonlocal shown
            shown = True
            try:
                self._show(session)
                yield
            except (Exception, asyncio.CancelledError):
                self._restore(session, [(raw, ())])
                raise
            finally:
                session.dirty = True
                self._changed()

        try:
            message = session.composer.select(raw, ids)
            if not message.text and not message.attachments:
                raise AppError("input.delivery.empty")
            if isinstance(session.controller, BrowseSession):
                session.selection.require_readable()
                if held := message.confirm_size((), confirmed=bool(confirmed)):
                    return self._over(held)
                await self._activate(session)
                if not self._sessions.owns(session) or message != session.composer.select(raw, ids):
                    raise AppError("input.attachments.stale")
            receipt = await self._submission.send(
                session, message, steer=how == "steer", confirmed=bool(confirmed), preview=preview
            )
        except (InvalidInput, InputRefused) as error:
            raise AppError.from_error(error) from error
        except asyncio.CancelledError:
            if self._closing():
                raise
            raise AppError("app.send.restored" if shown else "app.send.stopped") from None
        if receipt.over:
            return self._over(receipt.over)
        if receipt.consumed:
            session.composer.accepted(message)
        if receipt.route in ("queued", "steered"):
            session.dirty = True
            self._changed()
        if receipt.notice:
            self._notice(steer_notice("steer.queued", receipt.notice))
        return {"ok": True, **({receipt.route: True} if receipt.route != "sent" else {})}


class ComposerPanel:
    def __init__(self, sessions, platform, *, describe, emit, flush, notice, expedite):
        self._expedite = expedite
        self._sessions, self._platform, self._describe = sessions, platform, describe
        self._emit, self._flush, self._notice = emit, flush, notice
        self._ids = itertools.count(1)
        self.commands = {
            "attachments.add": self.add,
            "attachments.pick": self.pick,
            "attachments.remove": self.remove,
            "attachments.full": self.full,
            "session.unqueue": self.withdraw,
            "session.editQueued": self.edit,
            "session.sendQueued": self.send_queued,
        }

    def _session(self, params):
        session = self._sessions.get(params["id"])
        if session is None:
            raise AppError("session.closed")
        return session

    def _require(self, session, source):
        if self._sessions.for_handle(source) is not session:
            raise AppError("input.attachments.closed")

    def _admit(self, session, source, loaded):
        self._require(session, source)
        drafts = session.composer.attachments
        rejected = [item for item in loaded if isinstance(item, Rejection)]
        previous = carried_attachments(source)
        accepted, over = admit(
            [*previous, *drafts], [item for item in loaded if isinstance(item, Attachment)]
        )
        added = [replace(item, id=f"d{next(self._ids)}") for item in accepted]
        drafts.extend(added)
        held = overage([*previous, *drafts])
        rejected.extend(over)
        return {
            "added": [self._describe(a) for a in added],
            "rejected": describe_rejections(rejected) if rejected else "",
            "over": translate("attachment.over.now", amount=describe_overage(held))
            if held.over
            else "",
        }

    async def add(self, params):
        session = self._session(params)
        source, loaded = session.controller, []
        for item in params.get("files", []):
            self._require(session, source)
            try:
                data = base64.b64decode(item.get("data", ""), validate=False)
            except ValueError:
                loaded.append(Rejection(str(item.get("name", "?")), WittyError("attachment.data")))
                continue
            loaded.append(
                await asyncio.to_thread(
                    load_bytes, str(item.get("name") or translate("attachment.pasted")), data
                )
            )
        return self._admit(session, source, loaded)

    async def pick(self, params):
        session = self._session(params)
        source = session.controller
        paths = await self._platform.pick_files(session.project)
        loaded = []
        for path in paths:
            self._require(session, source)
            loaded.append(await asyncio.to_thread(load_path, path))
        return self._admit(session, source, loaded)

    async def remove(self, params):
        draft = self._session(params).composer
        draft.attachments = [a for a in draft.attachments if a.id != params["attachmentId"]]

    async def full(self, params):
        # Transcript attachment IDs are not globally unique. An unknown tab must not fall back to another one.
        session, wanted = self._sessions.get(params.get("id")), params["attachmentId"]
        if session is None:
            return {"url": None}
        found = next(
            (a for a in session.composer.attachments if a.id == wanted), None
        ) or session.controller.transcript.attachment(wanted)
        if found is None:
            found = next(
                (
                    disk.page.attachments[wanted]
                    for disk in (history_page(session.controller), session.inspector.disk)
                    if disk and wanted in disk.page.attachments
                ),
                None,
            )
        return {"url": self._platform.full_picture(found) if found is not None else None}

    def withdraw_all(self, session, notice=""):
        if items := session.queue.drain():
            self.restore(session, items, notice)

    async def withdraw(self, params):
        session, wanted = self._session(params), params.get("queueId")
        if wanted is not None and not isinstance(wanted, str):
            raise AppError("input.withdraw.id")
        if wanted is None and session.queue:
            self.withdraw_all(session)
        elif wanted is not None and (item := session.queue.withdraw(wanted)) is not None:
            self.restore(session, [(item.text, item.attachments)])
        elif wanted is not None and session.controller is not None:
            return {"ok": await session.controller.retract_input(wanted)}
        else:
            return {"ok": False}
        return {"ok": True}

    async def edit(self, params):
        session = self._session(params)
        wanted, text = params.get("queueId"), params.get("text")
        if not isinstance(wanted, str) or not isinstance(text, str):
            raise AppError("input.queue.edit")
        changed = session.queue.edit(wanted, text)
        if changed:
            session.dirty = True
            self._flush()
        return {"ok": changed}

    async def send_queued(self, params):
        session, wanted = self._session(params), params.get("queueId")
        if not isinstance(wanted, str):
            raise AppError("input.queue.id")
        item = session.queue.find(wanted)
        if item is None:
            return {"ok": False}
        draft = [(item.text, item.attachments)]
        try:
            receipt = await self._expedite(session, item)
        except asyncio.CancelledError:
            self.restore(session, draft, translate("steer.interrupted"))
            raise
        if not self._sessions.owns(session) or receipt.status == "missing":
            return {"ok": False}
        session.dirty = True
        self._flush()
        if receipt.status == "accepted":
            return {"ok": True, "steered": True}
        if receipt.status == "first":
            return {"ok": True}
        if receipt.status in ("unknown", "detached", "withdrawn"):
            self.restore(
                session,
                draft,
                {
                    "unknown": translate("steer.unknown_delivery"),
                    "detached": translate("steer.detached"),
                    "withdrawn": "",
                }[receipt.status],
            )
        elif receipt.status == "busy":
            self._notice(translate("steer.pending"))
        elif receipt.status == "offline":
            self._notice(translate("steer.offline"))
        else:
            self._notice(steer_notice("steer.waiting", receipt.notice))
        return {"ok": False}

    def undelivered(self, session, result):
        if result.reason == "rejected":
            notice = translate("queue.rejected", failure=error_text(result.error))
        elif result.reason == "unknown":
            notice = error_text(result.error)
        else:
            notice = {
                "offline": translate("queue.offline"),
                "cancelled": translate("queue.cancelled"),
                "plan": translate("queue.plan"),
            }[result.reason]
        self.restore(session, result.items, notice)

    def unadopted(self, session):
        take = getattr(session.controller, "take_unadopted", None)
        if take and (items := take()):
            self.restore(session, items, translate("steer.unadopted"))

    def returned(self, session, settlement):
        items = settlement.items
        if not items or not self._sessions.owns(session):
            return
        if settlement.disconnected and settlement.waiting:
            notice = (
                translate("queue.disconnected")
                if settlement.was_running
                else translate("queue.offline")
            )
        elif settlement.waiting:
            notice = translate("queue.previous_failed")
        elif not settlement.pending[1]:
            notice = translate("queue.returned")
        else:
            notice = ""
        self.restore(session, items, notice)
        if any(attachments for _, attachments in items):
            held = overage(
                [*carried_attachments(session.controller), *session.composer.attachments]
            )
            if held.over:
                self._notice(translate("attachment.over.retry", amount=describe_overage(held)))
            elif settlement.pending and settlement.pending[1] and not settlement.waiting:
                self._notice(translate("attachment.retry"))

    def restore(self, session, items, notice=""):
        if not self._sessions.owns(session):
            return
        draft = session.composer
        text = draft.restore(items)
        self._emit(
            "restore",
            {
                "id": session.cid,
                "text": text,
                "attachments": [self._describe(a) for a in draft.attachments],
            },
        )
        if notice:
            self._notice(notice)
        session.dirty = True
        self._flush()
