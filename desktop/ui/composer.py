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
from core.session.messages import restored_draft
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
    def __init__(self, sessions, platform, *, describe, emit, flush, notice):
        self._sessions, self._platform, self._describe = sessions, platform, describe
        self._emit, self._flush, self._notice = emit, flush, notice
        self._ids = itertools.count(1)
        self.commands = {
            "attachments.add": self.add,
            "attachments.pick": self.pick,
            "attachments.remove": self.remove,
            "attachments.full": self.full,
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
