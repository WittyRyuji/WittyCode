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
from dataclasses import dataclass, field, replace

from core.prompt.attachment import (
    Attachment,
    Rejection,
    admit,
    describe_rejections,
    load_bytes,
    load_path,
    overage,
)
from core.prompt.handoff import carried_attachments
from core.prompt.input import SubmittedInput
from core.session.messages import EmptyMessage, restored_draft
from desktop.ui.browse_session import history_page
from desktop.ui.platform import AppError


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
            raise AppError("这个会话已经关闭。")
        return session

    def _require(self, session, source):
        if self._sessions.for_handle(source) is not session:
            raise AppError("会话已关闭或更换，没有添加附件。")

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
            "over": f"现在{held.describe()}，发送时会让你确认。" if held.over else "",
        }

    async def add(self, params):
        session = self._session(params)
        source, loaded = session.controller, []
        for item in params.get("files", []):
            self._require(session, source)
            try:
                data = base64.b64decode(item.get("data", ""), validate=False)
            except ValueError:
                loaded.append(Rejection(str(item.get("name", "?")), "数据已损坏。"))
                continue
            loaded.append(
                await asyncio.to_thread(load_bytes, str(item.get("name") or "粘贴的文件"), data)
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
            raise AppError("撤回的消息编号不合法。")
        if wanted is None and session.queue:
            self.withdraw_all(session)
        elif wanted is not None and (item := session.queue.withdraw(wanted)) is not None:
            self.restore(session, [(item.text, item.attachments)])
        else:
            return {"ok": False}
        return {"ok": True}

    async def edit(self, params):
        session = self._session(params)
        wanted, text = params.get("queueId"), params.get("text")
        if not isinstance(wanted, str) or not isinstance(text, str):
            raise AppError("排队的消息或它的内容不合法。")
        try:
            changed = session.queue.edit(wanted, text)
        except EmptyMessage:
            raise AppError("消息不能是空的：不想发这条，请点取消。") from None
        if changed:
            session.dirty = True
            self._flush()
        return {"ok": changed}

    async def send_queued(self, params):
        session, wanted = self._session(params), params.get("queueId")
        if not isinstance(wanted, str):
            raise AppError("排队的消息编号不合法。")
        item = session.queue.find(wanted)
        if item is None:
            return {"ok": False}
        draft = [(item.text, item.attachments)]
        try:
            receipt = await self._expedite(session, item)
        except asyncio.CancelledError:
            self.restore(session, draft, "引导已中断，投递状态不明；请先核对记录，未自动重发。")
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
                    "unknown": "引导投递状态不明，请先核对记录；内容已放回输入框，未自动重发。",
                    "detached": "会话绑定已改变，引导未被采纳；内容已放回输入框。",
                    "withdrawn": "",
                }[receipt.status],
            )
        elif receipt.status == "busy":
            self._notice("另一条引导正在投递，这条仍在排队。")
        elif receipt.status == "offline":
            self._notice("会话还没连上：连上之后这条会自动发出。")
        else:
            self._notice(f"没能引导本轮：{receipt.reason}。这条还在排队，本轮结束后发出。")
        return {"ok": False}

    def returned(self, session, settlement):
        items = settlement.items
        if not items or not self._sessions.owns(session):
            return
        if settlement.disconnected and settlement.waiting:
            notice = (
                "连接断开了：排队的消息没有发出，已放回输入框，重新连接后可以再发。"
                if settlement.was_running
                else "没有连上：消息已放回输入框，可以重试。"
            )
        elif settlement.waiting:
            notice = "上一轮没有成功：排队的消息没有发出，已放回输入框。"
        elif not settlement.pending[1]:
            notice = "这条消息没有发出，已放回输入框，可以重试。"
        else:
            notice = ""
        self.restore(session, items, notice)
        if any(attachments for _, attachments in items):
            held = overage(
                [*carried_attachments(session.controller), *session.composer.attachments]
            )
            if held.over:
                self._notice(
                    f"这条消息没有发送成功：附件已放回输入框。加上输入框里原有的附件，{held.describe()}，重试时会让你确认。"
                )
            elif settlement.pending and settlement.pending[1] and not settlement.waiting:
                self._notice("这条消息没有发送成功：附件已放回输入框，可以直接重试。")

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
