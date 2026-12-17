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

from core.fusion.tool.work_order import declarations, dispatch
from core.provider.inference import Shape, declare_tools
from tests.test_fusion_detail_flow import proposal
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


def test_a_model_bound_to_the_declared_schema_can_submit_every_plan_field(tmp_path: Path) -> None:
    schema = next(d for d in declarations() if d["name"] == "plan_init")["parameters"]

    def declared(value, node):
        if isinstance(value, dict):
            fields = node.get("properties", {})
            return {k: declared(v, fields[k]) for k, v in value.items() if k in fields}
        if isinstance(value, list):
            return [declared(v, node.get("items", {})) for v in value]
        return value

    constraints = proposal(5)
    constraints["tasks"][0].update(identity="Coder", deps=[], risk=0, checks=[])
    arguments = {"goal": "Report", "constraints": constraints}
    assert declared(arguments, schema) == arguments
    limits = {"constraints": {"user_limits": {"quote": "at most 3 steps", "steps": 3}}}
    assert declared(limits, schema) == limits

    async def scenario() -> None:
        api = _api(tmp_path / "orders.db", _Driver())
        api.project, api.plan_quality = tmp_path, lambda: 50
        (tmp_path / "design.txt").write_text("inventory = 4", encoding="utf-8")
        code, plan = await dispatch(api, "plan_init", declared(arguments, schema))
        assert code == 0 and [t["goal"] for t in plan["tasks"]] == ["Save the report."]

    asyncio.run(scenario())


def test_a_read_file_in_two_task_paths_is_refused_with_the_correction(tmp_path: Path) -> None:
    def task(name: str, paths: list[str]) -> dict:
        return {
            "id": name,
            "goal": f"Write {name}.txt",
            "paths": paths,
            "inputs": [{"artifact": "design.txt", "contract": "inventory"}],
            "outputs": [{"artifact": f"{name}.txt", "contract": "word"}],
        }

    detail = {
        "files": [{"path": p} for p in ("design.txt", "a.txt", "b.txt")],
        "relations": [],
        "acceptance": [{"object": "a.txt", "condition": "word"}],
    }

    async def scenario() -> None:
        api = _api(tmp_path / "orders.db", _Driver())
        api.project, api.plan_quality = tmp_path, lambda: 50
        (tmp_path / "design.txt").write_text("inventory = 4", encoding="utf-8")
        wrong = [task("a", ["design.txt", "a.txt"]), task("b", ["design.txt", "b.txt"])]
        code, message = await dispatch(
            api,
            "plan_init",
            {"goal": "Copy", "constraints": {"tasks": wrong, "complexity_detail": detail}},
        )
        assert code == 400 and "design.txt" in message and "inputs" in message
        right = [task("a", ["a.txt"]), task("b", ["b.txt"])]
        code, _ = await dispatch(
            api,
            "plan_init",
            {"goal": "Copy", "constraints": {"tasks": right, "complexity_detail": detail}},
        )
        assert code == 0

    asyncio.run(scenario())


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
