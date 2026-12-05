# --------------------------------------------------------------------------
# Info      :   Exercise checkpoint inspection without a live expert or provider.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Pause real local reads to change the owner before publication.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import asyncio
import json
import threading
from copy import deepcopy
from types import SimpleNamespace

import pytest

from core.fusion import checkpoint_evidence, verification_case as ledger
from core.fusion.expert import Expert
from core.session.output_store import OutputStore


@pytest.fixture
def interrupted(tmp_path):
    store = OutputStore(tmp_path / "outputs")
    agent = Expert(
        "author",
        "sample",
        "demo",
        "worker",
        status="interrupted",
        plan="plan",
        workstream="item",
        stage="worker",
        revision=1,
        session="physical",
        generation=2,
    )
    proof = ledger.stage_proof("plan", "item", 1, "worker", "author", "done", "Checked", ["result"])
    calls = {
        "report": {
            "status": "done",
            "tool": "submit_report",
            "report": store.put(ledger.page(proof)),
        }
    }
    journal = {
        "stage": "worker",
        "revision": 1,
        "attempt": 1,
        "expert": "author",
        "session": "physical",
        "generation": 2,
        "calls": calls,
    }
    case = {
        "next": "worker",
        "revision": 1,
        "spent": {"worker": 8},
        "receipts": {},
        "history": [
            {
                "stage": "worker",
                "reason": "interrupted; inspect before resuming",
                "journal": journal,
                "tokens": None,
            }
        ],
    }
    plan = {
        "activated": True,
        "cases": {"item": case},
        "spec": {"units": {"item": {"paths": [], "roster": ["worker", "runner"]}}},
    }
    current = [plan]
    commits = []

    def commit(owner, updates, expert):
        commits.append(expert)
        owner.update(updates)

    async def inspect():
        await checkpoint_evidence.reconcile(
            lambda: ("plan", current[0]),
            project=tmp_path,
            store=store,
            expert_for={agent.id: agent}.get,
            commit=commit,
        )

    return SimpleNamespace(**locals())


def test_bound_report_advances_once_without_refunding_the_interruption(interrupted):
    f = interrupted
    asyncio.run(f.inspect())
    asyncio.run(f.inspect())
    assert f.commits == [f.agent] and f.case["next"] == "runner"
    assert f.case["receipts"]["worker"]["detail"] == f.calls["report"]["report"]
    assert f.case["spent"] == {"worker": 8} and f.case["history"][0]["tokens"] is None


@pytest.mark.parametrize(
    "change",
    ["cancel", "replace_plan", "replace_case", "reserve", "generation", "session", "policy"],
)
def test_late_evidence_cannot_commit_into_a_changed_binding(interrupted, monkeypatch, change):
    f = interrupted

    async def scenario():
        loop = asyncio.get_running_loop()
        started, release = asyncio.Event(), threading.Event()
        read = f.store.read

        def delayed(ref):
            loop.call_soon_threadsafe(started.set)
            assert release.wait(4)
            return read(ref)

        monkeypatch.setattr(f.store, "read", delayed)
        inspecting = asyncio.create_task(f.inspect())
        try:
            await asyncio.wait_for(started.wait(), 3)
            if change == "cancel":
                f.plan["cancelled"] = True
            elif change == "replace_plan":
                f.current[0] = deepcopy(f.plan)
            elif change == "replace_case":
                f.plan["cases"]["item"] = deepcopy(f.case)
            elif change == "reserve":
                f.case["reserved"] = 4
            elif change == "generation":
                f.agent.generation += 1
            elif change == "session":
                f.agent.session = "replacement"
            else:
                f.plan["spec"]["units"]["item"]["paths"].append("notes.txt")
        finally:
            release.set()
            await inspecting

    asyncio.run(scenario())
    assert not f.commits and f.case["receipts"] == {} and f.case["next"] == "worker"


def test_observation_is_not_completion_even_beside_a_positive_report(interrupted):
    f = interrupted
    before = {"path": "notes.txt", "fingerprint": "absent"}
    f.calls["edit"] = {"status": "started", "before": before}
    (f.tmp_path / before["path"]).write_text("changed", encoding="utf-8")
    asyncio.run(f.inspect())
    asyncio.run(f.inspect())
    assert f.commits == [None] and f.case["next"] == "worker" and not f.case["receipts"]
    (observation,) = f.case["handoff"]["evidenceRefs"]
    note = json.loads(f.store.read(observation))
    assert note["before"] == before and note["observedAfter"] != before
    assert note["provesCompletion"] is False


@pytest.mark.parametrize("fault", ["wrong_report", "corrupt", "no_write", "different_expert"])
def test_inapplicable_evidence_does_not_advance(interrupted, fault):
    f = interrupted
    if fault == "wrong_report":
        f.calls["report"]["report"] = f.store.put(ledger.page({**f.proof, "plan": "other"}))
    elif fault == "corrupt":
        f.store._path(f.calls["report"]["report"]).write_text("damaged", encoding="utf-8")
    elif fault == "no_write":
        f.plan["spec"]["units"]["item"]["paths"] = ["entry.txt"]
    else:
        f.agent.workstream = "other"
    asyncio.run(f.inspect())
    assert not f.commits and f.case["next"] == "worker"


@pytest.mark.parametrize("status", ["interrupted", "retired"])
def test_save_failure_rolls_back_case_agent_and_serialized_checkpoint(interrupted, status):
    from core.provider.openai.errors import ChatGPTError
    from desktop.core.fusion.runtime import FusionRuntime

    f = interrupted
    original = deepcopy(f.case)
    f.agent.status = status
    saved = SimpleNamespace(fusion={"before": True})

    def fail():
        assert f.case["next"] == "runner"
        assert "done" in (f.agent.status, f.agent.replaced_status)
        saved.fusion = {"partial": True}
        raise ChatGPTError("disk full")

    host = SimpleNamespace(parent=SimpleNamespace(saved=saved), _checkpoint=fail)
    FusionRuntime._commit_evidence(host, f.case, {"next": "runner"}, f.agent)
    assert f.case == original and saved.fusion == {"before": True}
    assert (f.agent.status, f.agent.replaced_status) == (status, "")
