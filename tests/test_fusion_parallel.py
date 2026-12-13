# --------------------------------------------------------------------------
# Info      :   Functional expert affinity and actual overlapping model execution, using only…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-18
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Functional expert affinity and actual overlapping model execution, using only local fakes."""

from __future__ import annotations

import asyncio
import json

import pytest

from core.fusion.errors import WittyFusionError
from core.fusion.team.policy import Policy
from core.fusion.team.registry import FusionRegistry
from tests.chatgpt_support import finish_turn
from tests.fake_responses import call, calls, say
from tests.fakes import until

MAIN, WORKER = "chatgpt:gpt-6.1-sol", "chatgpt:gpt-6-luna"


def task(name, paths):
    return {
        "workstream": name,
        "paths": paths,
        "model": WORKER,
        "role": "worker",
        "task": "Implement this deliverable and report evidence.",
    }


def test_workstream_spans_files_reuses_context_and_round_trips(tmp_path):
    registry = FusionRegistry(tmp_path, Policy(MAIN, (WORKER,), WORKER))
    first = registry.assign_workstream(
        "Login flow", ("frontend/login.ts", "desktop/auth.py"), WORKER, "worker"
    )
    registry.begin(first.id)
    registry.finish(first.id, status="done", tokens=25)
    assert (
        registry.assign_workstream(
            "login FLOW", ("tests/auth.py", "docs/login.md"), WORKER, "worker"
        )
        is first
    )
    other = registry.assign_workstream("Documentation", ("docs/login.md",), WORKER, "worker")
    assert other.id != first.id, (
        "a file may participate in different responsibilities, not permanently own an expert"
    )
    restored = FusionRegistry.from_json(tmp_path, json.loads(json.dumps(registry.to_json())))
    assert restored.agents[first.id].workstream == "Login flow"
    assert (
        restored.assign_workstream("Login flow", ("frontend/session.ts",), WORKER, "worker").id
        == first.id
    )
    assert restored.tokens == 25


def test_concurrent_writers_conflicts_and_restored_incomplete_work(tmp_path):
    registry = FusionRegistry(tmp_path, Policy(MAIN, (WORKER,), WORKER))
    a = registry.assign_workstream("Login", ("frontend/auth", "desktop/auth.py"), WORKER, "worker")
    b = registry.assign_workstream("Icons", ("frontend/icons",), WORKER, "worker")
    conflict = registry.assign_workstream(
        "Auth tests", ("frontend/auth/test.ts",), WORKER, "worker"
    )
    unknown = registry.assign_workstream("Unscoped review", (), WORKER, "worker")
    registry.begin(a.id)
    registry.begin(b.id)
    with pytest.raises(WittyFusionError) as refusal:
        registry.begin(a.id)
    assert refusal.value.reason == "fusion.expert.running"
    for agent in (conflict, unknown):
        with pytest.raises(WittyFusionError) as refusal:
            registry.begin(agent.id)
        assert refusal.value.reason == "fusion.scope.overlap"
    assert registry.calls == 2
    restored = FusionRegistry.from_json(tmp_path, registry.to_json())
    assert restored.agents[a.id].status == restored.agents[b.id].status == "interrupted"
    with pytest.raises(WittyFusionError) as refusal:
        restored.begin(a.id)
    assert refusal.value.reason == "fusion.expert.resume"
    registry.finish(a.id, status="done", tokens=10)
    registry.begin(conflict.id)
    assert b.status == conflict.status == "running"


def test_legacy_module_archive_and_transferred_owner_can_adopt_a_workstream(tmp_path):
    registry = FusionRegistry(tmp_path, Policy(MAIN, (MAIN, WORKER), WORKER))
    old = registry.assign("src/auth", WORKER, "worker")
    archive = registry.to_json()
    archive["version"] = 1
    for entry in archive["agents"]:
        entry.pop("workstream")
        entry.pop("paths")
    restored = FusionRegistry.from_json(tmp_path, archive)
    replacement = restored.transfer(old.id, MAIN, "worker")
    assert (
        restored.assign_workstream("src/auth", ("frontend/auth", "desktop/auth.py"), MAIN, "worker")
        is replacement
    )
    final = FusionRegistry.from_json(tmp_path, restored.to_json())
    assert final.agents[replacement.id].transferred_from == old.id
    assert final.agents[replacement.id].paths == ("frontend/auth", "desktop/auth.py")


@pytest.mark.fusion_gates
def test_acp_main_pushes_two_independent_work_orders_that_run_together(tmp_path):
    """A Devin Main queues and pushes two tasks; both experts run at once and each writes only its planned file."""
    from tests.app_support import ready_core
    from tests.fusion_acp_support import make_guarded_engine
    from tests.fusion_verified_support import evidence_responses, read_constraints

    names = ("login", "icons")
    proposal = {
        "tasks": [
            {
                "id": name,
                "goal": f"Deliver {name}.txt",
                "paths": [f"{name}.txt"],
                "acceptance": "The file exists.",
            }
            for name in names
        ]
    }

    base = read_constraints("Deliver both modules.")
    proposal["complexity_detail"] = {
        **base["complexity_detail"],
        "files": [{"path": f"{name}.txt"} for name in names],
    }
    for row in proposal["tasks"]:
        row.update(
            inputs=base["tasks"][0]["inputs"],
            outputs=[{"artifact": row["paths"][0], "contract": "module report"}],
        )

    started = set()

    def expert_step(body):
        """Hold the first write until the other expert has opened its own request."""
        if any(item.get("type") == "function_call_output" for item in body["input"]):
            assert started == set(names)
            return say("Delivered.")
        packet = json.dumps(body["input"])
        (name,) = [n for n in names if f"{n}.txt" in packet]
        started.add(name)
        if len(started) == 2:
            release.set()
        events = call(
            "create_file", {"file_path": f"{name}.txt", "content": name}, call_id=f"write-{name}"
        )
        # The driver must see response.created to acknowledge this push before Main pushes the next.
        return [events[0], ("hold", "both-started"), *events[1:]]

    release = None

    async def go():
        nonlocal release
        harness = make_guarded_engine(tmp_path)
        core, fake, _, _, _ = await ready_core(tmp_path, devin_engine=harness.engine)
        release = fake.fake.hold("both-started")
        try:
            await until(
                lambda: any(item["source"] == "devin" for item in core.catalog.models), timeout=20
            )
            cid = (
                await core.call(
                    "session.new",
                    {"projectId": str(tmp_path / "proj"), "settings": {"autonomy": "full"}},
                )
            )["id"]
            main = core.sessions[cid].controller
            main.team.enable(Policy("devin:swe-2-high", (WORKER,), WORKER))
            evidence = "Deliver the two independent module reports."
            (main.project / "evidence.txt").write_text(evidence, encoding="utf-8")
            fake.script(
                *(say(json.dumps(r)) for r in evidence_responses(evidence)), *[expert_step] * 4
            )
            assert main.send_prompt(
                "[fusion-v12-batch] Deliver both modules.\nMatrix constraints: "
                + json.dumps(proposal)
            )
            await finish_turn(main, timeout=45)
            experts = [c for c in main.manager.controllers if c.saved.origin.get("app") == "fusion"]
            assert len(experts) == 2
            for name in names:
                assert (main.project / f"{name}.txt").read_text() == name
            ledger = (
                main.manager.sessions.outputs(main.session_id).root.parent / "work_orders.sqlite"
            )
            import sqlite3

            with sqlite3.connect(ledger) as db:
                assert sorted(row[0] for row in db.execute("SELECT state FROM tasks")) == [
                    "completed",
                    "completed",
                ]
            assert [t.status for t in main.saved.turns] == ["done"]
        finally:
            await core.shutdown()

    asyncio.run(go())
