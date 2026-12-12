# --------------------------------------------------------------------------
# Info      :   Goal checkpoints survive an Desktop restart, but never restart unattended work on…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-15
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Goal checkpoints survive an Desktop restart, but never restart unattended work on their own."""

from __future__ import annotations

import asyncio

import pytest

from core.session.goal.goal import NEEDS_USER, Goal
from core.session.state import SessionState
from tests.app_support import ready_core
from tests.fake_responses import say
from tests.fakes import until
from tests.test_app_usage_models import new


def test_goal_is_saved_paused_and_only_resumes_when_explicitly_requested(tmp_path):
    async def go():
        core, plan, events, _, engine = await ready_core(tmp_path)
        cid = await new(core, events, tmp_path)
        try:
            plan.script(say("Need a decision.\nGOAL: BLOCKED choose a target"))
            assert (await core.call("session.goal", {"id": cid, "text": "finish the demo"}))["ok"]
            conv = core.sessions[cid]
            await until(lambda: conv.goals.active is None and bool(conv.controller.saved.goal))
            native = conv.controller.session_id
            assert Goal.from_json(engine.sessions.load(native).goal) == Goal(
                "finish the demo", 1, 0, status=NEEDS_USER, reason="blocked"
            ), "a goal waiting for the user is saved with its state and why"
        finally:
            await core.shutdown()
        again, next_plan, next_events, _, next_engine = await ready_core(tmp_path)
        try:
            reopened = (
                await again.call(
                    "session.openSaved", {"projectId": str(tmp_path / "proj"), "id": "cg:" + native}
                )
            )["id"]
            conv = again.sessions[reopened]
            await until(lambda: conv.controller.state is SessionState.READY)
            await asyncio.sleep(0.1)
            assert conv.goals.active is None and next_plan.requests == [], (
                "opening must not run a saved goal"
            )
            next_plan.script(say("Verified.\nGOAL: DONE"))
            assert (await again.call("session.goal", {"id": reopened, "text": "resume"}))["ok"]
            await until(lambda: conv.goals.active is None and not conv.controller.saved.goal)
            assert "finish the demo" in str(next_plan.requests[0]["input"])
            assert "第 2/20 轮" in str(next_plan.requests[0]["input"])
            assert not next_engine.sessions.load(native).goal
        finally:
            await again.shutdown()

    asyncio.run(go())


@pytest.mark.parametrize("cancel", ["off", "close"])
def test_cancelling_goal_preflight_cannot_send_or_publish_a_late_checkpoint(
    tmp_path, monkeypatch, cancel
):
    async def go():
        core, plan, events, _, _ = await ready_core(tmp_path)
        cid = await new(core, events, tmp_path)
        conv = core.sessions[cid]
        started, release = asyncio.Event(), asyncio.Event()

        async def refresh(_conv):
            started.set()
            await release.wait()

        monkeypatch.setattr(core.delivery, "refresh", refresh)
        try:
            pending = asyncio.create_task(core.call("session.goal", {"id": cid, "text": "first"}))
            await asyncio.wait_for(started.wait(), 2)
            assert not (await core.call("session.goal", {"id": cid, "text": "second"}))["ok"]
            if cancel == "close":
                await core.call("session.close", {"id": cid})
            else:
                assert (await core.call("session.goal", {"id": cid, "text": "off"}))[
                    "text"
                ] == "目标已取消。"
            release.set()
            assert not (await pending)["ok"]
            assert (
                conv.goals.active is None and not conv.controller.saved.goal and not plan.requests
            )
        finally:
            release.set()
            await core.shutdown()

    asyncio.run(go())


def test_clearing_a_paused_checkpoint_does_not_call_a_model(tmp_path):
    async def go():
        core, plan, events, _, _ = await ready_core(tmp_path)
        cid = await new(core, events, tmp_path)
        try:
            ctl = core.sessions[cid].controller
            ctl.saved.goal = Goal("demo", 3, 1).to_json()
            assert (await core.call("session.goal", {"id": cid, "text": "off"}))["ok"]
            assert not ctl.saved.goal and not plan.requests
            assert not (await core.call("session.goal", {"id": cid, "text": "resume"}))["ok"]
        finally:
            await core.shutdown()

    asyncio.run(go())
