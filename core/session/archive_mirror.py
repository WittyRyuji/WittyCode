# --------------------------------------------------------------------------
# Info      :   Keep durable session checkpoints and their logical archive in order.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Capture the archive destination before starting checkpoint I/O.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import logging
from collections.abc import Callable

from core.provider.openai.errors import ChatGPTError
from core.session.archive_binding import ARCHIVE_ORIGIN, ArchiveBinding
from core.session.record import SavedSession

log = logging.getLogger(__name__)
Segment = tuple[str, str, str]


class ArchiveMirror:
    """Legacy sessions stay unarchived. New and restored sessions never compact past missing evidence."""

    def __init__(
        self, *, record: Callable[[], SavedSession], create, restore, segment, adopt_outputs, notice
    ):
        self._record, self._create, self._restore = record, create, restore
        self._segment, self._outputs, self._notice = segment, adopt_outputs, notice
        self.binding: ArchiveBinding | None = None
        self.pending = self.broken = False

    def adopt(self, binding: ArchiveBinding) -> None:
        self._outputs(binding.archive.outputs)
        self._record().origin[ARCHIVE_ORIGIN] = binding.archive.sid
        self.binding, self.pending, self.broken = binding, False, False

    def _fail(self):
        first, self.broken = not self.broken, True
        log.warning("session archive unavailable", exc_info=True)
        if first:
            self._notice(
                "会话归档写入失败：原文证据未继续归档，压缩已被阻止；请检查存储设置与磁盘空间。"
            )

    def reopen(self):
        sid = self._record().origin.get(ARCHIVE_ORIGIN)
        if isinstance(sid, str):
            try:
                self.adopt(self._restore(sid))
            except Exception:
                self._fail()

    def begin(self):
        if self.pending and not self.broken:
            try:
                self.adopt(self._create())
            except Exception:
                self._fail()

    def capture(self, snapshot: SavedSession) -> Callable[[], None] | None:
        """Never append an unsent item or guess a native id; bind both ends before asynchronous I/O."""
        binding = self.binding
        segment = self._segment(binding) if binding is not None else None
        if segment is None:
            return None
        backend, connection, native = segment

        def publish():
            try:
                binding.ensure_instance(backend, native, connection)
                binding.sync(snapshot.items, snapshot.turns)
            except Exception:
                if self.binding is binding:
                    self._fail()
                else:
                    log.warning("could not synchronize a previous archive binding", exc_info=True)
            else:
                if self.binding is binding:
                    self.broken = False

        return publish

    def sync(self):
        publish = self.capture(self._record())
        if publish is not None:
            publish()

    def require_synced(self, action: str) -> ArchiveBinding | None:
        """Before handoff or compaction a legacy session may proceed, but a broken archive may not."""
        self.begin()
        if self.binding is not None and not self.broken:
            self.sync()
        if self.broken or self.pending:
            raise ChatGPTError(
                f"会话归档不可用，未进行{action}；原始历史完整保留。请检查归档目录或存储设置后重试。",
                code="archive",
            )
        return self.binding


def archive_segment(binding, model: str, sid: str, *, fusion: bool, native: str) -> Segment | None:
    if model.startswith("devin:"):
        return ("fusion", "devin", native) if native else None
    if model.startswith("factory:"):
        return "fusion", "factory", sid  # Guarded Factory sessions have host-owned identities.
    driver = "api" if model.startswith("api:") else "gpt"
    backend = "fusion" if fusion else ("wittyharness" if driver == "api" else "gpt")
    return backend, binding.local_connection(backend, driver) if binding else driver, sid
