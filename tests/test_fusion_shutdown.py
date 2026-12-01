"""Closing a Fusion conversation must reap active guarded ACP runners, without real model requests."""
from __future__ import annotations

import asyncio
import json

import pytest

from desktop.core.fusion.registry import Policy
from tests.app_support import ready_core
from tests.fake_responses import call
from tests.fakes import until
from tests.fusion_acp_support import make_guarded_engine
from tests.test_fusion_debate_runtime import _declare
from tests.test_fusion_identity_runtime import DEVIN, LIGHT, MAIN
from tests.test_fusion_route_runtime import UNIT_GATES


@pytest.mark.fusion_gates(*UNIT_GATES)
@pytest.mark.parametrize("main_model", [MAIN, DEVIN])
def test_shutdown_closes_an_active_acp_expert_and_its_main(tmp_path, main_model):
    async def go():
        harness = make_guarded_engine(tmp_path)
        core, model, _, _, _ = await ready_core(tmp_path, devin_engine=harness.engine)
        try:
            await until(lambda: any(item["source"] == "devin" for item in core.catalog.models), timeout=20)
            cid = (await core.call("session.new", {"projectId": str(tmp_path / "proj")}))["id"]
            main = core._by_cid[cid].controller
            main.enable_fusion(Policy(main_model, (DEVIN,), LIGHT, 0))
            unit = {"task": "[fusion-slow] Wait for cancellation.", "paths": [], "acceptance": "Check stock."}
            if main_model == DEVIN:
                prompt = "[fusion-frozen-matrix] " + json.dumps(unit)
            else:
                prompt = "Start the expert."
                model.script(_declare(), call("delegate_task", unit))
            assert main.send_prompt(prompt)
            def expert_running():
                return any(view.controller is not None and view.controller._acp is not None and view.controller._acp.active
                           for view in main.agents.values())
            await until(expert_running, timeout=30)
            expert, = main.agents.values()
            child = expert.controller
            plan = main._fusion.registry.plans[expert.record.plan]
            assert plan["activated"] and expert.record.stage == "worker" and expert.record.model == DEVIN
            processes = [client._process for client in harness.clients if client.running]
            assert processes
            await asyncio.wait_for(core.shutdown(), timeout=30)
            assert main.state.value == child.state.value == "closed"
            assert child._acp.client is None and child._acp.server is None and not child._acp._connections
            if main._acp is not None:
                assert main._acp.client is None and main._acp.server is None and not main._acp._connections
            assert all(process.returncode is not None for process in processes)
            assert all(not client.running for client in harness.clients)
        finally:
            await core.shutdown()
    asyncio.run(go())
