# --------------------------------------------------------------------------
# Info      :   Exercise persistence pairs through their actual writers and readers.
# Author    :   WittyCode contributors
# Date      :   2026-12-10
# Guide     :   Synthetic records contain no user history and make no model calls.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Writer-generated policy and expert records must survive archive hydration."""

from __future__ import annotations

import asyncio
import json
import logging
import subprocess
import sys
from dataclasses import replace
from types import SimpleNamespace

import pytest

from core.error.log import ErrorLog, ErrorLogHandler
from core.fusion.budget.metrics import Recorder, summary
from core.fusion.drive.store import Drive, KINDS
from core.fusion.errors import WittyFusionRestoreError
from core.fusion.plan import verification_case
from core.fusion.recovery.ledger import digest
from core.fusion.tool.contract import Report
from core.session.archive.store import SessionArchive
from core.session.record.indexed import IndexedSessionStore
from core.session.record.saved import SavedSession, SavedTurn
from core.session.record.store import SessionStore
from desktop.localization.messages import message
from tests.app_support import MODEL, OTHER_MODEL, ready_core, save_conversation
from core.fusion.team.agent_team import TeamSettings
from core.fusion.team import SEAT_ROLES
from core.fusion.team.policy import Policy
from core.fusion.team.registry import FusionRegistry


@pytest.mark.parametrize("seat,role", SEAT_ROLES.items())
@pytest.mark.parametrize("status", ["idle", "running", "done", "failed", "interrupted"])
def test_work_order_expert_writer_reader_symmetry(tmp_path, seat, role, status):
    """Use the production assignment and completion path for every writable work-order seat."""

    registry = FusionRegistry(
        tmp_path, Policy("chatgpt:main", ("chatgpt:worker",), "chatgpt:light")
    )
    expert = registry.assign_workstream(
        "Synthetic check", (), registry.policy.seat_model(seat), role, seat=seat, stage="work_order"
    )
    if status != "idle":
        registry.begin(expert.id)
    if status not in ("idle", "running"):
        registry.finish(expert.id, status=status, tokens=17)
    raw = registry.to_json()
    restored = FusionRegistry.from_json(tmp_path, json.loads(json.dumps(raw)))
    if status == "running":
        assert restored.agents[expert.id].status == "interrupted"
    else:
        assert restored.to_json() == raw
    assert restored.agents[expert.id].role == role


@pytest.mark.parametrize("previous", ["idle", "done", "failed", "interrupted"])
def test_retired_l1_check_survives_main_model_change(tmp_path, previous):
    """Generate retirement through the actual policy-edit writer, not a hand-edited archive."""

    registry = FusionRegistry(
        tmp_path, Policy("chatgpt:main", ("chatgpt:worker",), "chatgpt:light")
    )
    expert = registry.assign_workstream(
        "Historical check", (), "chatgpt:main", "main", seat="L1", stage="work_order"
    )
    if previous != "idle":
        registry.begin(expert.id)
        registry.finish(expert.id, status=previous, tokens=0)
    prepared = TeamSettings(SimpleNamespace(registry=registry)).prepare_policy(
        replace(registry.policy, main="chatgpt:next")
    )
    assert prepared.agents[expert.id].status == "retired"
    raw = prepared.to_json()
    assert FusionRegistry.from_json(tmp_path, json.loads(json.dumps(raw))).to_json() == raw


def test_l1_check_archive_opens_in_a_fresh_process_without_writing(tmp_path):
    """Reopen a writer-generated session with a Main-model check, preserving its exact bytes."""

    registry = FusionRegistry(
        tmp_path, Policy("chatgpt:main", ("chatgpt:worker",), "chatgpt:light")
    )
    registry.assign_workstream(
        "Synthetic check", (), "chatgpt:main", "main", seat="L1", stage="work_order"
    )
    store = SessionStore(tmp_path)
    ident = "a" * 32
    store.save(
        SavedSession(id=ident, project=str(tmp_path), model="main", fusion=registry.to_json())
    )
    archive = tmp_path / "sessions" / f"{ident}.json"
    before, stamp = archive.read_bytes(), archive.stat().st_mtime_ns
    code = """
import json, sys
from pathlib import Path
from core.fusion.team.registry import FusionRegistry
from core.session.record.store import SessionStore
root = Path(sys.argv[1])
saved = SessionStore(root).load(sys.argv[2])
restored = FusionRegistry.from_json(root, saved.fusion)
print(json.dumps([(agent.role, agent.seat) for agent in restored.agents.values()]))
"""
    result = subprocess.run(
        [sys.executable, "-B", "-c", code, str(tmp_path), ident],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    assert json.loads(result.stdout) == [["main", "L1"]]
    assert archive.read_bytes() == before and archive.stat().st_mtime_ns == stamp


def _checkpoint(registry, root):
    raw = registry.to_json()
    session = SavedSession("inventory", str(registry.project), fusion=raw)
    SessionStore(root).save(session)
    loaded = SessionStore(root).load(session.id)
    restored = FusionRegistry.from_json(registry.project, loaded.fusion)
    assert restored.to_json() == raw
    return restored


@pytest.mark.parametrize(
    "goal", ["Read\0the\nfile " + "x" * 80, "Count " + "x" * 60_000], ids=["control", "long"]
)
def test_drafted_order_preserves_goal_and_single_line_label(tmp_path, goal):
    from core.fusion.catalog.expert_catalog import MAX_NAME_CHARS
    from tests.fake_responses import say
    from tests.test_fusion_identity_runtime import _fusion

    async def scenario():
        async with _fusion(tmp_path) as (main, fake):
            api = main.active_team.orders.for_turn("draft")
            fake.script(
                say(json.dumps({"tasks": [{"id": "inspect", "goal": goal}]})), say("Checked")
            )
            code, plan = await api.plan_init("Inspect")
            assert code == 0, plan
            task = plan["tasks"][0]["task_id"]
            assert api.task_join(task) == 0
            assert api.task_budget(task, 1)[0] == 0
            result = await api.task_push(task)
            if result == 0:
                assert (await asyncio.wait_for(api.next_notice(), 10))["status"] == "completed"
            else:
                # Packet assembly may return the unsent order to idle after its first checkpoint.
                assert len(goal) > 60_000 and result[0] == 409, result
                assert len(fake.requests) == 1
            loaded = _checkpoint(main.active_team.registry, tmp_path)
            [expert] = loaded.agents.values()
            assert expert.task == goal
            assert len(expert.display_name) == MAX_NAME_CHARS
            assert expert.display_name.endswith("…")
            if "\0" in goal:
                assert expert.display_name.startswith("Read the file ")

    asyncio.run(scenario())


def test_transfer_of_an_order_retains_the_custom_identity_and_seat(tmp_path):
    policy = Policy(MODEL, (OTHER_MODEL, MODEL), OTHER_MODEL)
    registry = FusionRegistry(tmp_path, policy)
    owner = registry.assign_workstream(
        "task", (), MODEL, "worker", seat="L2", stage="work_order", identity="project-reviewer"
    )
    registry.begin(owner.id)
    registry.finish(owner.id, status="done", tokens=7)
    replacement = registry.transfer(owner.id, OTHER_MODEL, "worker")
    reopened = _checkpoint(registry, tmp_path)
    successor = reopened.agents[replacement.id]
    assert (successor.stage, successor.identity, successor.seat) == (
        "work_order",
        owner.identity,
        owner.seat,
    )
    assert successor.transferred_from == owner.id and reopened.agents[owner.id].status == "retired"


def test_allocations_and_task_measurements_keep_their_owner_after_reopen(tmp_path):
    from tests.test_fusion_allocation import _item

    policy = Policy("chatgpt:main", ("chatgpt:worker",), "chatgpt:light")
    recorder = Recorder()
    recorder.begin("inventory/" + "revision-" * 16)
    recorder.route("split")
    recorder.expert("Coder", tokens=8, seconds=1.25, first_request_tokens=4)
    recorder.expert("Runner", tokens=None, seconds=1.5)
    recorder.main(0, 0)
    recorder.runner(False)
    recorder.sampler(True)
    recorder.observer(wrong=True)
    recorder.misroute()
    recorder.compaction()
    recorder.drive({"shared_hits": 3, "rating_-1": 1})
    recorder.accept(False)
    record = recorder.finish()
    registry = FusionRegistry(tmp_path, policy, misroutes=record["misroutes"])
    registry.record_task(record)
    for destination in ("self", "coder", ""):
        recorder.begin("next-" + destination)
        recorder.route(destination)
        if destination:
            recorder.accept(True)
            recorder.runner(True)
            recorder.sampler(False)
        registry.record_task(recorder.finish())
    items = [
        _item(),
        _item(id="count", workstream="Counts", deps=["w1"], paths=[], role="light", score=0.2),
        _item(id="review", workstream="Review", deps=["count"], paths=[], score=0.9),
    ]
    registry.freeze(items, 50)
    registry.freeze([_item(score=0.6, new_facts="Changed inventory format")], 50)
    author = registry.assign("Inventory", policy.workers[0], "worker", seat="L2")
    registry.begin(author.id)
    registry.finish(author.id, status="done", tokens=8)
    opened = _checkpoint(registry, tmp_path)
    assert opened.misroutes == summary(opened.task_metrics)["misroutes"] == 1
    assert [opened.allocation_for(item["workstream"], item["role"])["seat"] for item in items] == [
        "L2",
        "L3",
        "L1",
    ]
    assert opened.assign("Inventory", policy.workers[0], "worker", seat="L2").id == author.id
    assert opened.task_metrics[0] == record


@pytest.mark.parametrize(
    "outcome", ["done", "concerns", "blocked", "needs_context", "interrupted", "missing"]
)
def test_frozen_unit_round_trips_each_generated_stage_and_receipt(tmp_path, outcome):
    policy = Policy("chatgpt:main", ("chatgpt:worker",), "chatgpt:light")
    roster = {}
    for stage, seat, role, identity in [
        ("worker", "L2", "worker", "Coder"),
        ("runner", "L3", "light", "Runner"),
        ("review", "L1", "main", "QualitySampler"),
    ]:
        model = policy.seat_model(seat)
        roster[stage] = dict(
            model=model,
            actual_model=model,
            seat=seat,
            role=role,
            identity=identity,
            expert=identity,
        )
    unit = {"paths": ["stock.txt"], "roster": roster, "deps": []}
    spec = {"format": 1, "units": {"stock": unit}}
    key = digest(spec)
    # unitPlans is legacy input. Only the recovery cursor and its proofs are still written.
    initial = dict(
        next="worker", revision=1, receipts={}, paused="", attempts={}, spent={}, repairs=0
    )
    frozen = {"activated": True, "spec": spec, "cases": {"stock": initial}}
    registry = FusionRegistry(tmp_path, policy, plans={key: frozen})
    for stage, binding in roster.items():
        case = registry.plans[key]["cases"]["stock"]
        assert case["next"] == stage
        agent = registry.assign_workstream(
            "stock",
            tuple(unit["paths"]) if stage == "worker" else (),
            binding["model"],
            binding["role"],
            identity=binding["identity"],
            plan=key,
            stage=stage,
            seat=binding["seat"],
        )
        registry.begin(agent.id)
        result = outcome if stage == "review" else "done"
        interrupted = result == "interrupted"
        report = (
            None
            if result in ("missing", "interrupted")
            else Report(result, "Checked", ("stock.txt",), (), ())
        )
        registry.finish(agent.id, status="interrupted" if interrupted else "done", tokens=7)
        verification_case.advance(
            case,
            unit,
            stage,
            report,
            accepted=report is not None,
            interrupted=interrupted,
            reason="",
            steps=3,
            expert=agent.id,
        )
        registry = _checkpoint(registry, tmp_path)
        if result == "done":
            assert registry.plans[key]["cases"]["stock"]["receipts"][stage]["expert"] == agent.id
    final = registry.plans[key]["cases"]["stock"]
    assert final["next"] == {"done": "done", "concerns": "worker"}.get(outcome, "review")
    assert final["paused"] == {"done": "", "concerns": "repair", "missing": "missing evidence"}.get(
        outcome, outcome
    )


@pytest.mark.parametrize("project_bound", [True, False])
def test_drive_pointers_and_published_generations_survive_session_reopen(tmp_path, project_bound):
    root = tmp_path / "archive"
    archive = SessionArchive.create(root)
    project = tmp_path if project_bound else None
    drive = Drive(tmp_path / "drive", project, archive.sid)
    records = []
    for kind in KINDS:
        body = (kind + "\n") * (12000 if kind == "report" else 1)
        record = drive.put(kind, kind, "Inventory", body=body, open=True, paths=["stock.txt"])
        drive.set_open(record.id, False)
        quality = drive.rate(record.id, 1, "Matches inventory")
        records.append((replace(record, open=False, q=quality), body))
    saved = SavedSession(archive.sid, str(tmp_path), model="synthetic")
    for index, status in enumerate(
        ("done", "limit", "incomplete", "interrupted", "failed", "running")
    ):
        saved.turns.append(SavedTurn(index, 100.0 + index, status=status))
        saved.items.append(
            {"type": "message", "role": "user", "content": [{"type": "input_text", "text": status}]}
        )
    saved.fusion = FusionRegistry(
        tmp_path, Policy("chatgpt:main", ("chatgpt:worker",), "chatgpt:light")
    ).to_json()
    saved.origin["fusionOwner"] = archive.sid
    saved.tools = {r.id: {"status": "done", "pointers": list(r.pointers)} for r, _ in records}
    IndexedSessionStore(tmp_path).save(saved)
    first = archive.enter("gpt", "local", "one")
    event = archive.append_event(first, {"type": "user", "text": "Inventory"})
    prepared = archive.prepare_dump(first, [event], evicted=[event["id"]])
    archive.publish(prepared, {"text": "Stock"}, evicted=[event["id"]])
    second = archive.enter("devin", "other", "two")
    opened = SessionArchive.open(root, archive.sid)
    assert opened.current() == second and opened.manifest == archive.manifest
    assert opened.read_generation(1)["records"] == [event]
    checkpoint = IndexedSessionStore(tmp_path)
    loaded = checkpoint.load(saved.id)
    assert loaded == saved
    page = checkpoint.read_page(saved.id, project=saved.project)
    turns = page.turns
    while page.cursor.end:
        previous = page.cursor
        page = checkpoint.read_page(saved.id, previous, project=saved.project)
        assert page.cursor.end < previous.end
        turns = page.turns + turns
    assert turns == [(turn, [saved.items[turn.start]]) for turn in saved.turns]
    local = Drive(tmp_path / "drive", project, loaded.origin["fusionOwner"])
    for record, body in records:
        assert local.get(record.id) == record
        assert "".join(local.read(p) for p in loaded.tools[record.id]["pointers"]) == body


def test_policy_writer_reader_symmetry():
    """Cover scalar legacy and explicit multi-model pools through the public codec."""

    policy = Policy(
        "chatgpt:main",
        ("chatgpt:worker", "api:demo:worker"),
        "chatgpt:light",
        lights=("chatgpt:light", "devin:small"),
    )
    assert Policy.from_json(json.loads(json.dumps(policy.to_json()))) == policy


@pytest.mark.parametrize(
    "field,reason",
    [
        ("version", "state"),
        ("calls", "budget"),
        ("misroutes", "budget"),
        ("policy", "policy"),
        ("affinities", "policy"),
        ("unitPlans", "ledger"),
        ("allocations", "ledger"),
        ("agents", "expert_record"),
        ("retired_plan", "expert_record"),
        ("enabled", "mode"),
        ("model", "main_model"),
        ("owner", "owner"),
    ],
)
def test_restore_reports_the_failed_stage_without_rewriting_the_archive(tmp_path, field, reason):
    async def scenario():
        core, fake, _, _, engine = await ready_core(tmp_path)
        sink = ErrorLog(tmp_path / "isolated-profile")
        handler = ErrorLogHandler(sink)
        logger = logging.getLogger()
        logger.addHandler(handler)
        try:
            project = (tmp_path / "proj").resolve()
            ident = "a" * 32
            save_conversation(engine, project, ident, "Synthetic history")
            saved = engine.sessions.load(ident)
            registry = FusionRegistry(project, Policy(MODEL, (OTHER_MODEL,), OTHER_MODEL))
            registry.assign_workstream(
                "Synthetic check", (), MODEL, "main", seat="L1", stage="work_order"
            )
            saved.fusion = registry.to_json()
            if field in ("version", "calls", "misroutes"):
                saved.fusion[field] = -1
            elif field == "policy":
                saved.fusion["policy"]["main"] = "invalid:model"
            elif field == "affinities":
                saved.fusion["policy"]["affinities"] = {OTHER_MODEL: {"identity": ""}}
            elif field == "unitPlans":
                saved.fusion["unitPlans"] = []
            elif field == "allocations":
                saved.fusion["allocations"] = [{"workstream": "stock"}]
            elif field == "agents":
                saved.fusion["agents"][0]["role"] = "broken"
            elif field == "retired_plan":
                saved.fusion["agents"][0].update(status="retired", stage="runner", plan="absent")
            elif field == "enabled":
                saved.fusion["enabled"] = "broken"
            elif field == "model":
                saved.model = "gpt-6-luna"
            elif field == "owner":
                saved.origin["fusionOwner"] = ""
            engine.sessions.save(saved)
            path = engine.root / "sessions" / f"{ident}.json"
            original, stamp = path.read_bytes(), path.stat().st_mtime_ns
            before = len(fake.requests)
            with pytest.raises(WittyFusionRestoreError) as caught:
                await engine.open_saved(project, ident)
            assert caught.value.reason == "fusion.restore." + reason
            assert caught.value.code == (409 if reason in ("mode", "main_model") else 422)
            assert path.read_bytes() == original and path.stat().st_mtime_ns == stamp
            assert len(fake.requests) == before
            records = [
                json.loads(line)
                for p in sink.folder.glob("error.*.log")
                for line in p.read_text(encoding="utf-8").splitlines()
            ]
            record = next(row for row in records if row["reason"] == caught.value.reason)
            assert record["session_id"] == ident and record["stage"] == "fusion.restore"
            shown = caught.value.to_payload(message)
            assert shown["ErrorCode"] == caught.value.code and shown["ErrorMsg"]
            assert "invalid:model" not in json.dumps(shown)
        finally:
            logger.removeHandler(handler)
            handler.close()
            await core.shutdown()
        assert path.read_bytes() == original and path.stat().st_mtime_ns == stamp

    asyncio.run(scenario())
