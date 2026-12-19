# --------------------------------------------------------------------------
# Info      :   Reopen writer-generated work orders at the dispatch and settlement boundaries.
# Author    :   WittyCode contributors
# Date      :   2026-12-13
# Guide     :   Only the synthetic transport is substituted; all ledger mutations use the protocol.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Read durable work-order evidence independently of the process that sent the order."""

from __future__ import annotations

import asyncio
import hashlib
import json
import subprocess
import sys

import pytest

from core.fusion.check.checks import Checks
from core.fusion.task.contract_receipts import review_subject
from core.fusion.task.handoff import fallback
from core.fusion.task.job_store import (
    DomainError,
    delivery_baseline,
    dispatch_of,
    execution_view,
    task_of,
)
from core.fusion.task.task_get_result import order_card, record_result, total_usage
from core.fusion.task.task_push import pending_binding
from core.fusion.task.types import Binding
from core.fusion.task.work_policy import RuntimeWorkPolicy
from core.fusion.team import SEAT_ROLES
from core.fusion.team.policy import Policy
from tests.test_fusion_detail_flow import proposal
from tests.test_fusion_v12_contract import _Driver, _api, _formal, _get_plan, _queue


def _open(root, driver, turn="first"):
    api = _api(root / "orders.sqlite", driver, turn=turn)
    api.project = root
    api.plan_quality = lambda: 50
    return api


def _read_order(root, plan_id, ticket):
    api = _open(root, _Driver())
    plan = _get_plan(api, plan_id)
    with api.store.transaction() as db:
        row = task_of(db, api.owner, ticket.task)
        binding = pending_binding(db, ticket)
        return {
            "plan": plan,
            "dispatch": dict(dispatch_of(db, ticket)),
            "binding": [binding.professor_id, binding.session_id] if binding else None,
            "writes": [
                r[0]
                for r in db.execute(
                    "SELECT path FROM delivery_writes WHERE task=? AND generation=? ORDER BY path",
                    (ticket.task, ticket.generation),
                )
            ],
            "baseline": delivery_baseline(db, ticket.task, ticket.generation),
            "receipt": review_subject(db, ticket.task, plan["dependency_graph"]),
            "view": execution_view(db, row),
            "result": api.task_get_result(ticket.task, 0),
        }


@pytest.mark.parametrize("existing", [False, True])
def test_dispatch_bindings_leases_and_artifacts_survive_a_fresh_reader(tmp_path, existing):
    root = tmp_path.resolve()
    report = root / "report.txt"
    (root / "design.txt").write_bytes(b"inventory")
    if existing:
        report.write_bytes(b"draft")
    before = hashlib.sha256(b"draft").hexdigest() if existing else None
    binding = Binding("writer", "native-order")

    class Writer(_Driver):
        async def start(self, delivery, task):
            self.reserved = _read_order(root, plan_id, delivery.ticket)
            delivery.begin(binding, writes=(report,), root=root)
            self.claimed = _read_order(root, plan_id, delivery.ticket)
            return binding

    driver = Writer()
    api = _open(root, driver)
    code, plan = asyncio.run(api.plan_init("Report", proposal(5)))
    assert code == 0, plan
    plan_id = plan["plan_id"]
    task = plan["tasks"][0]["task_id"]
    assert {**_get_plan(_open(root, driver), plan_id), "candidates": []} == plan
    ticket = _queue(api, task)
    assert _read_order(root, plan_id, ticket)["dispatch"]["phase"] == "queued"
    assert asyncio.run(api.task_push(task)) == 0
    started = _read_order(root, plan_id, ticket)
    assert driver.reserved["binding"] is None and not driver.reserved["writes"]
    assert driver.reserved["baseline"] == {}
    for phase, snapshot in [
        ("reserved", driver.reserved),
        ("claimed", driver.claimed),
        ("started", started),
    ]:
        assert snapshot["dispatch"]["phase"] == phase
        assert snapshot["dispatch"]["run_turn"] == (0 if phase == "started" else None)
        assert snapshot["view"]["state"] == ("running" if phase == "started" else "queued")
        if phase != "reserved":
            assert snapshot["binding"] == ["writer", "native-order"]
            assert snapshot["writes"] == [str(report)]
            assert snapshot["baseline"] == {"report.txt": before}
    assert started["plan"]["state"] == "active" and started["result"][0] == 409
    report.write_bytes(b"inventory report")
    facts = {**_formal("completed"), "completed": ["write report"], "remaining": []}
    assert record_result(_open(root, driver), ticket, facts) == 0
    ended = _read_order(root, plan_id, ticket)
    assert ended["dispatch"]["phase"] == "ended" and ended["view"]["state"] == "completed"
    assert ended["result"][0] == 0 and ended["result"][1]["completed"] == facts["completed"]
    assert ended["receipt"] == {"report.txt": hashlib.sha256(report.read_bytes()).hexdigest()}
    assert ended["baseline"] == started["baseline"] and ended["writes"] == started["writes"]
    code = """
import json, sys
from pathlib import Path
from core.fusion.task.job_store import Ticket
from tests.persistence.test_order_roundtrip import _read_order
root, plan, task, generation = sys.argv[1:]
print(json.dumps(_read_order(Path(root), plan, Ticket(task, int(generation)))))
"""
    child = subprocess.run(
        [sys.executable, "-B", "-c", code, str(root), plan_id, task, str(ticket.generation)],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    assert json.loads(child.stdout) == ended


@pytest.mark.parametrize("known", [False, True])
@pytest.mark.parametrize("confirmed", [False, True])
def test_handoff_observation_and_split_usage_round_trip(tmp_path, known, confirmed):
    (tmp_path / "design.txt").write_bytes(b"inventory")
    driver = _Driver()
    api = _open(tmp_path, driver)
    limits = {
        "quote": "Use 5 steps, 90 seconds, 70 tokens, no continuations.",
        "steps": 5,
        "seconds": 90,
        "tokens": 70,
        "continuations": 0,
    }
    api.user_quote_turn = lambda quote: "source" if quote == limits["quote"] else None
    code, plan = asyncio.run(api.plan_init("Report", {**proposal(5), "user_limits": limits}))
    assert code == 0, plan
    task = plan["tasks"][0]["task_id"]
    ticket = _queue(api, task)
    assert asyncio.run(api.task_push(task)) == 0
    report = tmp_path / "report.txt"
    report.write_bytes(b"pending")
    observed = {
        "call": "write",
        "path": "report.txt",
        "before": None,
        "after": hashlib.sha256(report.read_bytes()).hexdigest(),
        "ref": "drive:write",
        "provesCompletion": False,
    }
    usage = {
        "steps": 5,
        "seconds": 12,
        "tokens": 24 if known else 0,
        "tokens_known": int(known),
        "approval_seconds": 9,
    }
    wrapup = {"steps": 1, "tokens_known": int(known)}
    if known:
        wrapup.update(tokens=15, seconds=4, approval_seconds=2)
    facts = {
        **_formal("paused"),
        "reason": "budget.steps",
        "usage": usage,
        "wrapup": wrapup,
        "observations": [observed],
    }
    handoff = fallback(facts)
    if confirmed:
        handoff.update(
            confirmed=True, next="Recheck totals", evidence=["drive:inventory"], need_steps=2
        )
    facts["handoff"] = handoff
    assert record_result(api, ticket, facts) == 0
    reopened = _open(tmp_path, driver)
    assert _get_plan(reopened, plan["plan_id"])["user_limits"] == {**limits, "user_turn": "source"}
    expected = {"task_id": task, "run_turn": 0, **facts}
    assert reopened.task_get_result(task, 0) == [0, expected]
    assert record_result(reopened, ticket, facts) == 0
    with reopened.store.transaction() as db:
        assert review_subject(db, task, plan["dependency_graph"]) == {}
        assert total_usage(db, task) == {"steps": 5, "seconds": 12, "tokens": usage["tokens"]}
        card = order_card(db, api.owner, task, "demo-expert", f"demo-{task}")
        assert card["continuations"] == 0 and card["handoff"] == handoff
        assert card["round"] == {
            "steps": 5,
            "seconds": 12,
            "tokens": 24 if known else None,
            "tokensKnown": known,
        }
        assert card["wrapup"] == {
            "steps": 1,
            "seconds": wrapup.get("seconds"),
            "tokens": wrapup.get("tokens"),
            "tokensKnown": known,
        }
        raw = json.loads(db.execute("SELECT facts FROM results").fetchone()[0])
        assert not {"handoff", "observations", "wrapup"} & raw.keys()
        assert raw["usage"] == total_usage(db, task)
    for update in (
        {"wrapup": {**wrapup, "approval_seconds": 8}},
        {"observations": [{**observed, "ref": "drive:other"}]},
        {"handoff": {**handoff, "confirmed": not confirmed}},
    ):
        with pytest.raises(DomainError) as exc:
            record_result(reopened, ticket, {**facts, **update})
        assert exc.value.code == 409
    assert _open(tmp_path, driver).task_get_result(task, 0) == [0, expected]


@pytest.mark.parametrize(
    "reason", ["fusion.observer.repeat", "fusion.observer.stuck", "failed", "cancelled"]
)
def test_outcomes_and_observer_reports_across_takeover(tmp_path, reason):
    driver = _Driver()
    path = tmp_path / "orders.sqlite"
    api = _api(path, driver)
    code, plan = asyncio.run(api.plan_init("Two work orders"))
    assert code == 0
    plan_id = plan["plan_id"]
    task, other = (item["task_id"] for item in plan["tasks"])
    ticket, waiting = _queue(api, task), _queue(api, other)
    assert asyncio.run(api.task_push(task)) == 0
    outcome = "paused" if reason.startswith("fusion.observer.") else reason
    facts = {
        **_formal(outcome),
        "reason": reason,
        "usage": {"tokens_known": 0, "approval_seconds": 0},
    }
    if outcome == "paused":
        facts["watch_report"] = "drive:" + reason
    assert record_result(api, ticket, facts) == 0
    later = _api(path, driver, turn="next")
    assert asyncio.run(later.resume(0, plan_id)) == 0
    reopened = _api(path, driver, turn="next")
    original = _get_plan(reopened, plan_id)
    assert original["state"] == "superseded" and original["tasks"][0]["state"] == outcome
    successor = _get_plan(reopened, original["successor"])
    assert [item["task_id"] for item in successor["tasks"]] == (
        [other] if outcome == "cancelled" else [task, other]
    )
    assert reopened.task_get_result(task, 0) == [0, {"task_id": task, "run_turn": 0, **facts}]
    assert record_result(reopened, ticket, facts) == 0
    with reopened.store.transaction() as db:
        assert dispatch_of(db, waiting)["phase"] == "void"
        assert "watch_report" not in json.loads(
            db.execute("SELECT facts FROM results").fetchone()[0]
        )
    assert driver.starts == [ticket]


@pytest.mark.parametrize("seat", SEAT_ROLES)
def test_execution_reader_recovers_author_and_check_selection_reasons(tmp_path, seat):
    policy = Policy(
        "chatgpt:lead",
        ("chatgpt:author", "chatgpt:peer"),
        "chatgpt:small",
        reasoning={"worker:chatgpt:author": "medium"},
    )
    driver = _Driver()
    driver.place = RuntimeWorkPolicy(lambda: policy, None).place
    available = next(m for m in policy.seat_pool(seat) if m != policy.workers[0])
    driver.checks = Checks(lambda: policy, lambda model, role: {} if model == available else None)
    path = tmp_path / "orders.sqlite"
    api = _api(path, driver)
    tasks = [
        {"id": "a", "goal": "Write", "paths": ["report.txt"], "checks": ["runner"]},
        {"id": "b", "goal": "Read"},
    ]
    code, plan = asyncio.run(api.plan_init("Verify", {"tasks": tasks}))
    assert code == 0, plan
    reopened = _api(path, driver)
    assert {**_get_plan(reopened, plan["plan_id"]), "candidates": []} == plan
    with reopened.store.transaction() as db:
        views = [execution_view(db, task_of(db, api.owner, t["task_id"])) for t in plan["tasks"]]
    orders = [v["placement"] for v in views if not v.get("check")]
    assert orders == [
        dict(zip(("seat", "model", "effort", "reason"), driver.place(i, "Coder"))) for i in range(2)
    ]
    runner = next(v for v in views if v.get("check") == "runner")
    assert runner["identity"] == "Runner"
    assert runner["placement"]["model"] == available and runner["placement"]["seat"] == seat
    assert runner["placement"]["reason"].startswith("check: ")
