# --------------------------------------------------------------------------
# Info      :   Check sparse V1.2 declarations and deferred work-order delivery.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-03
# Guide     :   Compare public receipts with independent transport expectations.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The transport cannot grant authority, expose internals or retarget an old push."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from core.fusion.work_order_tools import declarations, dispatch
from core.provider.inference import Shape, declare_tools
from tests.test_fusion_v12_contract import _Driver, _api, _error, _formal


@pytest.mark.parametrize("flat", [True, False])
def test_wire_does_not_require_optional_protocol_arguments(*, flat: bool) -> None:
    payload = declare_tools(declarations(), Shape(flat_tools=flat))
    tools = {t["name"]: t for t in (payload if flat else payload[0]["tools"])}
    required = {
        "plan_init": ["goal"],
        "task_join": ["task_id"],
        "task_budget": ["task_id", "is_newrun"],
        "task_push": ["task_id"],
        "resume": ["typeid", "id"],
        "task_get_result": ["task_id", "run_turn"],
    }
    assert {name: tool["parameters"]["required"] for name, tool in tools.items()} == required
    assert all(t["parameters"]["additionalProperties"] is False for t in tools.values())
    assert tools["plan_init"].get("strict") is False
    assert tools["task_budget"].get("strict") is False


def test_wire_preserves_the_ticket_before_an_await_and_returns_exact_receipts(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        driver = _Driver()
        api = _api(tmp_path / "jobs.sqlite", driver)
        for name in ("plan_join", "_deliver", "authorize", "__init__"):
            _error(await dispatch(api, name, {}), 400)
        _error(await dispatch(api, "plan_init", {"goal": "g", "allowed": True}), 400)
        _error(await dispatch(api, "task_join", {}), 400)
        code, plan = await dispatch(api, "plan_init", {"goal": "Check inventory"})
        task = {"task_id": plan["tasks"][0]["task_id"]}
        assert code == 0 and await dispatch(api, "task_join", task) == 0
        assert (await dispatch(api, "task_budget", {**task, "is_newrun": 1}))[0] == 0
        stale = dispatch(api, "task_push", task)
        driver.ids = ("b",)
        amend = {"goal": "Amend inventory plan", "plan_id": plan["plan_id"]}
        assert (await dispatch(api, "plan_init", amend))[0] == 0
        driver.ids = ("a", "b")
        assert (await dispatch(api, "plan_init", amend))[0] == 0
        assert await dispatch(api, "task_join", task) == 0
        assert (await dispatch(api, "task_budget", {**task, "is_newrun": 1}))[0] == 0
        _error(await stale, 409)
        driver.allowance = 0
        _error(await dispatch(api, "task_push", task), 409)
        assert not driver.starts
        driver.allowance = 80
        assert await dispatch(api, "task_push", task) == await dispatch(api, "task_push", task) == 0
        assert len(driver.starts) == 1
        from core.fusion.task.task_get_result import record_result

        record_result(api, driver.starts[0], _formal("failed", checkpoint=None))
        code, result = await dispatch(api, "task_get_result", {**task, "run_turn": 0})
        assert code == 0 and result["outcome"] == "failed"
        assert result["usage"] == {"tokens": 7, "tokens_known": 0, "approval_seconds": 0}

    asyncio.run(scenario())
