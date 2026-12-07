# --------------------------------------------------------------------------
# Info      :   Publish a generated context view only against its original session and archive.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Stage before generation; release on every path that does not publish.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import logging
import time
from copy import deepcopy

from core.harness import compact
from core.provider.errors import InferenceError

log = logging.getLogger(__name__)


class SummaryCommit:
    def __init__(self, saved, history, *, mirror, writer, current):
        self.saved, self.history, self._mirror = saved, history, mirror
        self._writer, self._current = writer, current
        self.previous = deepcopy(saved.compaction)
        self.start = int(self.previous.get("upto") or 0) if self.previous else 0
        self.synthetic = compact.synthetic_count(self.previous)
        self.binding = mirror.require_synced("压缩")
        self._pending = None
        self._closed = False
        if self.binding is not None:
            try:
                self._pending = self.binding.prepare(history, self.start, self.synthetic)
            except Exception as error:
                raise InferenceError(
                    "会话归档暂存失败，未进行摘要；原始历史完整保留。请检查存储空间或归档目录。",
                    code="archive",
                ) from error

    def close(self) -> None:
        self._closed = True
        pending, self._pending = self._pending, None
        if pending is not None:
            try:
                self.binding.abort(pending)
            except Exception:
                log.warning("could not drop a staged summary", exc_info=True)

    def current(self) -> bool:
        return (
            not self._closed
            and self._current()
            and self.saved.compaction == self.previous
            and self._mirror.binding is self.binding
            and not self._mirror.broken
        )

    def publish(self, result, *, model, for_switch, fixed, target, continuity) -> bool:
        if (
            not self.current()
            or result is None
            or not (result.fits or for_switch and result.after + fixed <= compact.budget(target))
        ):
            return False
        upto = compact.log_index(result.cut, self.start, self.synthetic)
        entry = {
            "upto": upto,
            "summary": result.summary,
            "kept": result.kept,
            "at": time.time(),
            "before": result.before,
            "after": result.after,
            "model": model,
            "mechanical": result.mechanical,
        }
        if continuity:
            entry["continuity"] = continuity
        if (
            for_switch
            and upto != len(self.saved.items)
            or not compact.boundary_ok(self.saved.items, upto, after_turn=for_switch)
            or compact.view_of(self.saved.items, entry, self.saved.masked) != result.view
        ):
            return False
        # A previous async save may itself append to this archive. Drain it outside publish's archive lock.
        self._writer.flush()
        if not self.current():
            return False
        self._closed = True
        used, previous = self.saved.context_used, self.saved.compaction
        self.saved.compaction, self.saved.context_used = entry, 0
        try:
            if self._pending is not None:
                self.binding.publish(
                    self._pending,
                    entry,
                    checkpoint=lambda _: self._writer.now(required=True, already_synced=True),
                )
                self._pending = None
            elif for_switch:
                self._writer.now(required=True)
        except BaseException as error:
            self.saved.compaction, self.saved.context_used = previous, used
            if isinstance(error, Exception) and not isinstance(error, InferenceError):
                raise InferenceError(
                    "摘要已生成，但归档提交失败；压缩未生效，原始历史完整保留。", code="archive"
                ) from error
            raise
        if not for_switch and self.saved.prompt.get("current"):
            self.saved.prompt["instructions"] = self.saved.prompt["current"]
        self.history[:] = result.view
        return True
