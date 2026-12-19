# --------------------------------------------------------------------------
# Info      :   Tests of fusion recovery.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-27
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio

from core.fusion.budget import case as case_budget
from core.fusion.recovery import ledger as recovery
from core.fusion.plan import verification_case as ledger
from tests.chatgpt_support import finish_turn
from tests.fake_responses import say
from tests.test_fusion_debate_runtime import _declare
from tests.test_fusion_identity_runtime import _fusion, _output, _turn
from tests.test_fusion_route_runtime import UNIT_GATES


def test_manual_resume_inherits_a_simple_execution(tmp_path):
    async def go():
        async with _fusion(tmp_path, active=UNIT_GATES) as (main, fake):
            await _turn(main, fake, _declare("simple", "execute"), say("Partial details."))
            original = main.saved.turns[-1]
            fake.script(
                _declare("complex", "execute", call_id="new-declaration"), say("More details.")
            )
            assert main.send_prompt("继续")
            await finish_turn(main)
            resumed = main.saved.turns[-1]
            assert resumed.fusion_task == original.fusion_task and resumed.fusion_kind == "simple"
            assert not resumed.fusion_plan and not main.active_team.registry.plans
            assert "continue" in _output(main, "new-declaration").lower()
            fake.script(say("More on the original task."))
            assert main.send_prompt("继续")
            await finish_turn(main)
            assert "Original task: Check the inventory." in str(fake.requests[-1]["input"])

    asyncio.run(go())
