# --------------------------------------------------------------------------
# Info      :   A consumer cannot start on the strength of a completed upstream status.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-09
# Guide     :   Run with the managed test runner.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""A consumer cannot start on the strength of a completed upstream status."""

import asyncio
from types import SimpleNamespace

import pytest

from core.fusion.check.checks import Checks
from core.fusion.task.task_get_result import record_result
from core.fusion.task.task_push import capture
from tests.test_fusion_v12_contract import _Driver, _api, _formal, _queue, write_with_shell


def proposal():
    a = {"artifact": "seat.py", "contract": "investigate(question)"}
    b = {"artifact": "scheduler.py", "contract": "dispatch(questions)"}
    rows = [
        {
            "id": name,
            "goal": name,
            "deps": [],
            "paths": [out["artifact"]] if out else [],
            "outputs": [out] if out else [],
            "inputs": inputs,
            "acceptance": "Check the declared interface",
        }
        for name, out, inputs in [
            ("seat", a, []),
            ("scheduler", b, []),
            ("integration", None, [a, b]),
        ]
    ]
    return {
        "tasks": rows,
        "complexity_detail": {
            "files": [{"path": p} for p in ("seat.py", "scheduler.py")],
            "relations": [],
            "acceptance": [{"object": "delivery", "condition": "implements both APIs"}],
        },
    }


@pytest.mark.parametrize(
    "fault", [None, "missing", "failed_review", "changed", "stale", "uncomputed"]
)
def test_contract_dispatch_checks_current_artifacts_and_actual_verdict(tmp_path, fault):
    async def scenario():
        driver = _Driver()
        desk = Checks(lambda: SimpleNamespace(preference=0), None)
        desk.seat = lambda *_: ("L3", "review", None, "other author")
        driver.checks = desk
        driver.place = lambda ordinal, identity, versions: ("L2", "writer", None, "configured")
        api = _api(tmp_path / "ledger.db", driver)
        api.project, api.plan_quality = tmp_path, lambda: 0
        code, plan = await api.plan_init("contracts", proposal())
        assert code == 0, plan
        tasks = {t["goal"]: t for t in plan["tasks"] if not t.get("check")}
        checks = {t["target"]: t for t in plan["tasks"] if t.get("check")}
        assert tasks["seat"]["deps"] == tasks["scheduler"]["deps"] == []
        consumer = tasks["integration"]["task_id"]
        assert set(plan["dependency_graph"]["deps"][consumer]) == set(checks) | {
            c["task_id"] for c in checks.values()
        }
        consumer_ticket = _queue(api, consumer)
        assert (await api.task_push(consumer))[0] == 409 and not driver.starts
        for name in ("seat", "scheduler"):
            target = tasks[name]["task_id"]
            ticket = _queue(api, target)
            assert await api.task_push(target) == 0
            path = name + ".py"
            if fault is None:
                await write_with_shell(tmp_path, path, "b'implementation'")
            elif fault != "missing" or name != "seat":
                (tmp_path / path).write_text("implementation", encoding="utf-8")
            record_result(
                api,
                ticket,
                {
                    **_formal("completed"),
                    "completed": ["shell" if fault is None else "create_file " + path],
                },
            )
            assert (await desk.start(api, target))[0][1] == 0
            check = capture(api, checks[target]["task_id"])
            review = {
                "status": "failed" if fault == "failed_review" and name == "seat" else "passed",
                "result": "Checked the interface",
            }
            record_result(api, check, {**_formal("completed"), "review": review})
        if fault == "changed":
            (tmp_path / "seat.py").write_text("new unchecked version", encoding="utf-8")
        if fault in ("stale", "uncomputed"):
            with api.store.transaction(write=True) as db:
                db.execute(
                    "UPDATE plans SET constraints_json=json_set(constraints_json,'$._graph.version','other')"
                    if fault == "stale"
                    else "UPDATE plans SET constraints_json=json_remove(constraints_json,'$._graph')"
                )
        receipt = await api.task_push(consumer)
        if fault:
            assert receipt[0] == 409 and consumer_ticket not in driver.starts, receipt
        else:
            assert receipt == 0 and driver.starts[-1] == consumer_ticket
            code, extra = await desk.request(api, tasks["seat"]["task_id"], "qs")
            assert code == 0 and driver.starts[-1].task == extra["task_id"]
            assert extra["task_id"] not in plan["dependency_graph"]["deps"]

    asyncio.run(scenario())
