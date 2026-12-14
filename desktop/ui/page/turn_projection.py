# --------------------------------------------------------------------------
# Info      :   Render a bounded live conversation window with deltas against delivered views.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Snapshot rendering can run ahead of publication; never use it as the receiver's base.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from core.session.turn.record import Turn
from desktop.ui.page.turn_window import view_window


class TurnProjection:
    def __init__(self) -> None:
        self.window = view_window()
        self._rendered: dict[str, tuple[Turn, int, dict]] = {}

    def retranslate(self) -> None:
        # Keep the paging cursor and all expanded turns; only their presentation changed.
        self._rendered.clear()
        self.window.sent.clear()

    def render(self, turn: Turn, encode: Callable[[Turn], dict]) -> dict:
        previous = self._rendered.get(turn.id)
        if previous is None or previous[0] is not turn or previous[1] != turn.version:
            previous = self._rendered[turn.id] = (turn, turn.version, encode(turn))
        return previous[2]

    def sync(self, source: Sequence[Turn], encode: Callable[[Turn], dict]) -> dict[str, Any] | None:
        if self.window.source is not source:
            self._rendered.clear()
        payload = self.window.sync(source, lambda turn: self.render(turn, encode))
        if payload and (payload["all"] or payload.get("trim")):
            plan = None
            for i in range(self.window.start - 1, -1, -1):
                if (earlier := source[i].plan) is not None:
                    plan = {
                        "id": earlier.id,
                        "steps": [{"text": s.text, "state": s.status} for s in earlier.steps],
                    }
                    break
            payload["history"]["olderPlan"] = plan
        return payload
