# --------------------------------------------------------------------------
# Info      :   A new conversation started with the goal button: its first round, then a stop by hand.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-06
# Guide     :   Real page and Python service with a local fake model; the goal flow is the /goal one.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""A new conversation started with the goal button: its first round, then a stop by hand."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

import pytest

from core.session import goal as goals
from core.session.state import SessionState
from tests.electron_support import open_rig, run
from tests.fake_responses import say
from tests.fakes import until

pytestmark = pytest.mark.ui


def test_the_goal_button_starts_a_new_conversation_as_a_goal_and_a_stop_ends_it(tmp_path):
    async def scenario():
        rig = await open_rig(tmp_path)
        try:
            await rig.wait_for('button[aria-label="新会话"]')
            await rig.click('button[aria-label="新会话"]')
            await rig.wait_for(".tab.current", 0)  # The blank conversation has no tab yet.
            first, *rest = say("Started on the build.")
            rig.plan.script([first, ("hold", "round"), *rest], say("never sent"))
            await rig.click(".goal-toggle")
            assert (
                await rig.js("document.querySelector('.goal-toggle').getAttribute('aria-pressed')")
                == "true"
            )
            await rig.send("make the build green")
            await until(lambda: bool(rig.plan.requests), timeout=15)
            sent = json.dumps(rig.plan.requests[0], ensure_ascii=False)
            opening = json.dumps(goals.opening("make the build green"), ensure_ascii=False)[1:-1]
            assert opening in sent, "the first request is the goal, not an ordinary message"
            conv = rig.core.order[-1]
            assert conv.goals.active is not None
            await rig.wait_for(".send.stop")
            if evidence := os.environ.get("WITTYCODE_TEST_EVIDENCE"):
                await rig.shot(".composer", Path(evidence) / "goal-button-first-round.png")
            await rig.click(".send.stop")
            rig.plan.release("round")
            await until(
                lambda: conv.goals.active is None and conv.controller.state is SessionState.READY,
                timeout=15,
            )
            await asyncio.sleep(0.5)
            assert len(rig.plan.requests) == 1, "a round stopped by hand is not followed"
            assert (conv.goals.last.status, conv.goals.last.reason) == (
                goals.NEEDS_USER,
                "stopped",
            )
            await rig.wait_text(".turn:last-of-type", "目标先停下了", timeout=10)
        finally:
            await rig.finish()

    run(scenario())
