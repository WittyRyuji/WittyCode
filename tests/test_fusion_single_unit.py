# --------------------------------------------------------------------------
# Info      :   Production dispatch has no unbound expert execution, including simple turns.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-01
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Production dispatch has no unbound expert execution, including simple turns."""

import asyncio

import pytest

from tests.fake_responses import call, say
from tests.test_fusion_debate_runtime import _declare
from tests.test_fusion_identity_runtime import _fusion, _turn

pytestmark = pytest.mark.fusion_gates


@pytest.mark.parametrize("gate", ["v3", "brief", "report", "acceptance", "inject", "route"])
def test_missing_execution_gate_never_dispatches_a_legacy_expert(tmp_path, gate):
    async def run():
        async with _fusion(tmp_path) as (main, fake):
            main.manager.settings.fusion_gates = {gate: False}
            args = {"task": "Count.", "paths": [], "acceptance": "Count reported."}
            await _turn(
                main,
                fake,
                _declare("simple", "execute"),
                call("delegate_task", args),
                call("delegate_tasks", {"tasks": [args]}),
                say("No dispatch."),
            )
            assert not main.agents and not main.active_team.registry.plans
            assert not any(
                t["name"] in ("delegate_task", "delegate_tasks")
                for r in fake.requests
                for t in r["tools"]
            )

    asyncio.run(run())
