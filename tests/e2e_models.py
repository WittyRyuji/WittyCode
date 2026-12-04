# --------------------------------------------------------------------------
# Info      :   Script model events for whole-window tests without importing a window toolkit.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-03
# Guide     :   Imported by tests only; product code never imports it.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Script model events for whole-window tests without importing a window toolkit."""

from __future__ import annotations

from typing import Any

from tests.app_support import without_numbered_reply
from tests.fakes import until


def user_parts(request: dict[str, Any]) -> list[dict[str, Any]]:
    messages = [
        item
        for item in request["input"]
        if item.get("type") == "message" and item.get("role") == "user"
    ]
    return messages[-1]["content"] if messages else []


def user_text(request: dict[str, Any]) -> str:
    parts = user_parts(request)
    return without_numbered_reply(parts[0]["text"]) if parts else ""


class Model:
    """Script each answer ahead of the send; hold it until the test observes the running turn."""

    def __init__(self, rig: Any) -> None:
        self.rig = rig
        self.plan = rig.plan
        self.keys: list[str] = []
        self.released = 0

    def next(self, *events: Any, hold: bool = True) -> None:
        """Script one reply, optionally pausing before its first event."""

        if hold:
            key = f"t{len(self.keys) + 1}-{id(self)}"
            self.keys.append(key)
            self.plan.script([("hold", key), *[e for group in events for e in group]])
        else:
            self.plan.script([e for group in events for e in group])

    def go(self) -> None:
        """Let the oldest held answer through."""

        self.plan.release(self.keys[self.released])
        self.released += 1

    def go_all(self) -> None:
        while self.released < len(self.keys):
            self.go()

    @property
    def requests(self) -> list[dict[str, Any]]:
        return self.plan.requests

    @property
    def prompts(self) -> list[str]:
        return [user_text(r) for r in self.plan.requests]

    async def asked(self, count: int = 1, timeout: float = 30.0) -> None:
        await until(lambda: len(self.plan.requests) >= count, timeout=timeout)


async def devin_listed(rig: Any) -> None:
    """Wait for Devin's model discovery before starting a session against its fake peer."""

    await until(
        lambda: any(m.get("source") == "devin" for m in rig.core.catalog.models), timeout=20
    )


async def new_conversation(rig: Any, *, tab_count: int = 1, autonomy: str | None = None) -> Model:
    """Open an editable draft; it joins the project list only after a successful first send."""

    await rig.core.call(
        "session.new",
        {"projectId": str(rig.project), **({"autonomy": autonomy} if autonomy else {})},
    )
    await rig.wait_for(".tab", tab_count)
    await rig.wait_text(".statusbar .st-left", "就绪")
    return Model(rig)
