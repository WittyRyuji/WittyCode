# --------------------------------------------------------------------------
# Info      :   Crash at real delivery boundaries and reopen without replaying work.
# Author    :   WittyCode contributors
# Date      :   2026-12-13
# Guide     :   Only the subprocess below exits abruptly, in its own temporary profile.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from core.fusion.plan.verification_case import stage_proof
from core.fusion.recovery import ledger
from core.fusion.task.task_push import Delivery
from core.session.view.observe import TurnObserver
from desktop.setting.profile import AppSettings
from tests.chatgpt_support import make_engine
from tests.fake_responses import FakeResponses, call, say
from tests.test_fusion_identity_runtime import LIGHT, WORKER, _fusion, _gates, _turn
from tests.test_fusion_order_strategies import _order


def _frozen(main, *, incomplete):
    registry = main.active_team.registry
    path = "delivery.txt"
    roster = {
        "worker": {"model": WORKER, "seat": "L2", "role": "worker", "identity": "Coder"},
        "runner": {"model": LIGHT, "seat": "L3", "role": "light", "identity": "Runner"},
    }
    unit = {"roster": roster, "paths": [path], "artifacts": [path]}
    spec = {"format": 1, "units": {"stock": unit}}
    key = ledger.digest(spec)
    reason = "interrupted; inspect before resuming"
    case = {
        "revision": 1,
        "receipts": {},
        "paused": reason,
        "next": "worker",
        "attempts": {"worker": 1},
        "spent": {"worker": 4},
        "artifactBaseline": {path: "absent"},
    }
    registry.plans[key] = {"activated": True, "spec": spec, "cases": {"stock": case}}
    expert = registry.assign_workstream(
        "stock", [path], WORKER, "worker", identity="Coder", plan=key, seat="L2", stage="worker"
    )
    expert.status = "running"
    content = b"four"
    (main.project / path).write_bytes(content)
    proof = stage_proof(key, "stock", 1, "worker", expert.id, "done", "Counted", [path])
    digest = hashlib.sha256(content).hexdigest()
    edit = {
        "status": "started",
        "tool": "create_file",
        "before": {"path": path, "fingerprint": "absent"},
    }
    if not incomplete:
        edit.update(status="done", write={"path": path, "before": "absent", "after": digest})
    journal = {
        "attempt": 1,
        "stage": "worker",
        "expert": expert.id,
        "generation": expert.generation,
        "session": expert.session_id,
        "revision": 1,
        "calls": {
            "edit": edit,
            "report": {
                "tool": "submit_report",
                "status": "done",
                "report": main._outputs.put(ledger.page(proof)),
                "artifacts": {path: digest},
            },
        },
    }
    case["history"] = [{"stage": "worker", "seconds": 3, "reason": reason, "journal": journal}]
    main.active_team.checkpoint()
    return key, expert.id


async def _crash(root, mode):
    from core.extension import skills

    skills.USER_HOME = root / "isolated"
    async with _fusion(root, active=("drive",)) as (main, fake):
        await _turn(main, fake, say("Ready."))
        ids = {"main": main.session_id}
        if mode.startswith("frozen"):
            ids["plan"], ids["expert"] = _frozen(main, incomplete=mode == "frozen_pending")
            if mode == "frozen_review":
                key = ids["plan"]
                case = main.active_team.registry.plans[key]["cases"]["stock"]
                review = ledger.digest([key, "stock", 1, "worker", 1])
                case["budgetReview"] = {
                    "id": review,
                    "stage": "worker",
                    "thresholds": ["steps"],
                    "facts": [],
                }
                event = {"review": review, "stage": "worker", "revision": 1}
                case["budgetRequest"] = {
                    "id": "fusion-budget-" + ledger.digest([key, "stock", event]),
                    "event": event,
                    "status": "pending",
                }
                main.active_team.checkpoint()
        else:
            api, task, _ = await _order(main, fake, paths=("delivery.txt",))
            ids["task"] = task
            with api.store.transaction() as db:
                ids["plan"] = db.execute("SELECT plan FROM tasks WHERE id=?", (task,)).fetchone()[0]
        (root / "ids.json").write_text(json.dumps(ids), encoding="utf-8")
        if mode.startswith("frozen"):
            os._exit(23)
        if mode == "claimed":
            Delivery.accept = lambda *args: os._exit(23)
        elif mode == "during_edit":

            def stop_after_write(self, tool, outcome):
                assert tool.name == "create_file" and not outcome.is_error, outcome
                os._exit(23)

            TurnObserver.call_done = stop_after_write
        else:
            Delivery.finish = lambda *args: os._exit(23)
        fake.script(
            call("create_file", {"file_path": "delivery.txt", "content": "four"}, call_id="edit"),
            say("Four."),
        )
        assert await api.task_push(task) == 0
        await asyncio.wait_for(api.next_notice(), 10)
        raise AssertionError("missed the requested crash boundary")


def _stamp(path):
    return path.stat().st_mtime_ns, hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.parametrize(
    "mode",
    [
        "frozen_report",
        "frozen_review",
        "frozen_pending",
        "claimed",
        "during_edit",
        "before_settle",
        "legacy",
        "wrong_generation",
        "no_archive",
    ],
)
def test_restart_reconciles_only_its_own_archived_attempt(tmp_path, mode, monkeypatch):
    peer = subprocess.run(
        [sys.executable, "-m", "tests.fusion.test_interrupt_evidence", str(tmp_path), mode],
        timeout=30,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert peer.returncode == 23, (peer.stdout, peer.stderr)
    ids = json.loads((tmp_path / "ids.json").read_text(encoding="utf-8"))
    project = tmp_path / "project"
    path = project / "delivery.txt"
    before = _stamp(path) if mode != "claimed" else None

    async def inspect():
        with FakeResponses() as fake:
            engine = make_engine(tmp_path, fake, settings=AppSettings(fusion_gates=_gates("drive")))
            try:
                for _ in range(2):
                    main = await engine.open_saved(project, ids["main"])
                    team = main.active_team
                    if mode.startswith("frozen"):
                        case = team.registry.plans[ids["plan"]]["cases"]["stock"]
                        assert case["spent"] == {"worker": 4}
                        if mode == "frozen_review":
                            assert case["budgetRequest"]["status"] == "stale"
                            assert not ledger.awaiting_user(case) and not case["budgetReview"]
                        if mode != "frozen_pending":
                            assert case["next"] == "runner" and not case["paused"]
                            assert case["receipts"]["worker"]["expert"] == ids["expert"]
                            assert team.registry.agents[ids["expert"]].status == "done"
                        else:
                            assert case["next"] == "worker" and not case["receipts"]
                            (ref,) = case["handoff"]["evidenceRefs"]
                            assert ref.startswith("d-")
                            proof = json.loads(team.drive.read(ref))
                            assert (
                                proof["provesCompletion"] is False
                                and proof["reason"] == "fusion.order.lost_run"
                            )
                    else:
                        api = team.orders.for_turn("takeover")
                        task = ids["task"]
                        with monkeypatch.context() as patch:
                            if mode in ("legacy", "wrong_generation", "no_archive"):
                                (expert,) = team.registry.agents.values()
                                load = main.manager.sessions.load

                                def archived(key):
                                    saved = load(key)
                                    if key != expert.session_id:
                                        return saved
                                    if mode == "no_archive":
                                        return None
                                    if mode == "legacy":
                                        saved.origin.pop("fusionOrder")
                                    else:
                                        saved.origin["fusionOrder"]["generation"] += 1
                                    return saved

                                patch.setattr(main.manager.sessions, "load", archived)
                            assert await api.resume(0, ids["plan"]) == 0
                        code, result = api.task_get_result(task, 0)
                        assert code == 0, result
                        with api.store.transaction() as db:
                            assert db.execute("SELECT count(*) FROM results").fetchone()[0] == 1
                            assert db.execute("SELECT phase FROM dispatch").fetchone()[0] == "ended"
                            assert db.execute("SELECT sum(held) FROM plans").fetchone()[0] == 0
                            raw = json.loads(db.execute("SELECT facts FROM results").fetchone()[0])
                            assert "observations" not in raw
                        if mode in ("before_settle", "legacy"):
                            assert result["outcome"] == "completed" and result["reason"] == "Four."
                            assert result["completed"] == ["create_file delivery.txt"]
                            if mode == "legacy":
                                assert result["usage"]["tokens_known"] == 0
                            else:
                                assert result["usage"]["tokens_known"] == 1
                                assert result["usage"]["steps"] == 2
                        else:
                            assert (
                                result["outcome"] == "failed"
                                and result["reason"] == "fusion.order.lost_run"
                            )
                            assert not result["completed"]
                            if mode == "during_edit":
                                (row,) = result["observations"]
                                assert row["call"] == "edit" and row["path"] == "delivery.txt"
                                assert row["provesCompletion"] is False and row["ref"].startswith(
                                    "d-"
                                )
                                proof = json.loads(team.drive.read(row["ref"]))
                                assert (
                                    not proof["provesCompletion"]
                                    and proof["observedAfter"]["fingerprint"] == row["after"]
                                )
                    await main.close()
                    assert not fake.requests
                    assert (_stamp(path) if path.exists() else None) == before
            finally:
                await engine.close_all()

    asyncio.run(inspect())


def test_archived_usage_excludes_waits_and_does_not_invent_missing_measurements():
    from core.fusion.recovery.lost_order import _usage
    from core.session.record.saved import SavedSession, SavedTurn

    saved = SavedSession("worker", "project", turns=[SavedTurn(0, 20, 39.5)], usage={"input": 37})
    saved.origin["fusionOrder"] = {
        "spent": 30,
        "steps": 3,
        "approvalSeconds": 15.5,
        "tokensKnown": True,
    }
    assert _usage(saved, {}) == {
        "steps": 3,
        "tokens": 7,
        "tokens_known": 1,
        "seconds": 4,
        "approval_seconds": 16,
    }
    saved.origin["fusionOrder"].update(steps=False, spent="unknown", approvalSeconds=None)
    assert _usage(saved, {}) == {"tokens_known": 0}


if __name__ == "__main__":
    asyncio.run(_crash(Path(sys.argv[1]), sys.argv[2]))
