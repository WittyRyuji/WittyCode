# --------------------------------------------------------------------------
# Info      :   Replay the observable conversation contracts before and after the refactor.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Drive the desktop command boundary against isolated synthetic backends.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""S0 regression samples, independent of generated design files and local run reports."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from desktop.ui.service.platform import AppError
from core.session.state import SessionState
from tests.app_support import ready_core
from tests.fake_responses import fail
from tests.fakes import until
from tests.test_desktop_app import devin_core, last_turn, new_session, png_upload
from tests.test_app_follow_up import blocks_of_last_turn, queued_texts, running_turn, stop_all


async def _steer_and_cancel(root: Path) -> list[object]:
    """Wait at observable barriers rather than comparing clocks or generated identifiers."""

    core, turns, events, cid = await running_turn(root)
    try:
        trace = [[turns.prompts[0], len(turns.plan.requests)]]
        receipt = await core.call(
            "session.send", {"id": cid, "text": "also the docs", "how": "steer"}
        )
        await until(lambda: any(b.get("steer") for b in blocks_of_last_turn(events)))
        part = next(b for b in blocks_of_last_turn(events) if b.get("steer"))
        visible = [part["kind"], part["text"], part.get("pending"), queued_texts(events, cid)]
        turns.end()
        await until(lambda: len(turns.plan.requests) == 2)
        accepted = [turns.prompts[-1], len(core.sessions[cid].controller.transcript.turns)]
        stopped = await core.call("session.stop", {"id": cid})
        await until(lambda: last_turn(events)["status"] == "interrupted")
        return [
            *trace,
            receipt,
            visible,
            accepted,
            stopped,
            ["interrupted", len(turns.plan.requests)],
        ]
    finally:
        await stop_all(core, turns)


async def _rejected_send(root: Path) -> list[object]:
    """Capture attachment rejection, draft restoration, and a command with no delivery."""

    core, plan, events, _, _ = await ready_core(root)
    try:
        cid = await new_session(core, events, root / "proj")
        files = [png_upload("demo.png"), {"name": "empty.bin", "data": "", "type": ""}]
        admitted = await core.call("attachments.add", {"id": cid, "files": files})
        (view,) = admitted["added"]
        plan.script(fail("invalid_request_error", "sample rejection"))
        receipt = await core.call(
            "session.send", {"id": cid, "text": "try this", "attachmentIds": [view["id"]]}
        )
        await until(lambda: bool(events.of("restore")))
        draft = events.last("restore")
        restored = [draft["text"], [a["name"] for a in draft["attachments"]], len(plan.requests)]
        with pytest.raises(AppError) as refused:
            await core.call("session.send", {"id": "not-a-session", "text": "never deliver"})
        return [
            [view["name"], view["kind"], admitted["rejected"]],
            receipt,
            restored,
            [type(refused.value).__name__, str(refused.value), len(plan.requests)],
        ]
    finally:
        await core.shutdown()


async def _native_disconnect(root: Path) -> list[object]:
    """Count prompts at the fake service so reconnect cannot silently repeat a send."""

    core, _, events, _, native = await devin_core(root)
    try:
        cid = await new_session(core, events, root / "proj", modelId="devin:swe-2-high")
        controller = core.sessions[cid].controller
        session = controller.session_id

        def counts() -> list[object]:
            """Separate the conversation prompt from the independent title request."""

            prompts = native.requests("session/prompt")
            return [
                controller.state.value,
                sum(p.get("sessionId") == session for p in prompts),
                len(prompts),
            ]

        sent = await core.call("session.send", {"id": cid, "text": "[crash] demo"})
        await until(lambda: controller.state == SessionState.DEAD, 15)
        dead = counts()
        receipt = await core.call("session.reconnect", {"id": cid})
        await until(lambda: controller.state == SessionState.READY, 15)
        return [sent, dead, receipt, counts()]
    finally:
        try:
            await core.shutdown()
        finally:
            await native.engine.close_all()


@pytest.mark.parametrize(
    "sample, expected",
    [
        (
            _steer_and_cancel,
            [
                ["first", 1],
                {"ok": True, "steered": True},
                ["user", "also the docs", True, []],
                ["also the docs", 1],
                None,
                ["interrupted", 2],
            ],
        ),
        (
            _rejected_send,
            [
                ["demo.png", "image", "• empty.bin：[400] 文件是空的。"],
                {"ok": True, "prepared": True},
                ["try this", ["demo.png"], 1],
                ["AppError", "这个会话已经关闭。", 1],
            ],
        ),
        (
            _native_disconnect,
            [
                {"ok": True, "prepared": True},
                ["dead", 1, 2],
                None,
                ["ready", 1, 2],
            ],
        ),
    ],
    ids=["steer-stop", "attachments-restore", "disconnect-no-replay"],
)
def test_conversation_contract_replays_twice(tmp_path, monkeypatch, sample, expected):
    """Both independent runs must match the original baseline, not just each other."""

    for index in range(2):
        home = tmp_path / str(index)
        home.mkdir()
        for key in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME"):
            monkeypatch.setenv(key, str(home))
        monkeypatch.setenv("WITTYCODE_SETTINGS", str(home / "settings.json"))
        assert asyncio.run(sample(home)) == expected
