# --------------------------------------------------------------------------
# Info      :   Idle conversations switch Fusion mode without replaying work or losing expert…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-17
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Idle conversations switch Fusion mode without replaying work or losing expert ownership."""

from __future__ import annotations

import asyncio
import sqlite3
from copy import deepcopy
from types import SimpleNamespace

import pytest

from desktop.ui.service.platform import AppError
from core.session.archive.binding import archive_sid_of
from core.harness.errors import WittyHarnessError
from core.fusion.errors import WittyFusionError
from core.fusion.team.policy import Policy
from core.session.archive.io import INDEX_NAME
from core.session.archive.store import SessionArchive
from core.session.archive.io import ArchiveIOError
from tests.app_support import ready_core
from tests.chatgpt_support import finish_turn
from tests.fake_responses import call, say
from tests.fakes import until

SOL = "chatgpt:gpt-6.1-sol"
LUNA = "chatgpt:gpt-6-luna"
TASK = {"scope": "src/module", "model": LUNA, "role": "worker", "task": "Inspect the module."}


def configure(core):
    core.settings.fusion_main = SOL
    core.settings.fusion_workers = [LUNA]
    core.settings.fusion_light = LUNA
    core.settings.fusion_reasoning = {SOL: "high", LUNA: "low"}


async def choose(core, cid, model):
    """Inspect the applied handoff before starting another turn, so usage/ownership assertions remain deterministic.

    Selection alone no longer applies a handoff. The real select -> send path, including failed sends and drafts, is
    exercised separately in test_model_switch_pending.py; these lifecycle tests cover the application phase itself.
    """
    result = await core.call("session.choose", {"id": cid, "field": "model", "value": model})
    conv = core.sessions[cid]
    if result.get("ok") and conv.selection.target is not None:
        await core.choices.apply_pending(conv)
        core.choices.clear(conv)
    return result


def test_delayed_model_authorization_does_not_write_a_closed_team(tmp_path, monkeypatch):
    async def go():
        core, plan, _, _, _ = await ready_core(tmp_path)
        try:
            configure(core)
            cid = (
                await core.call(
                    "session.new", {"projectId": str(tmp_path / "proj"), "fusion": True}
                )
            )["id"]
            runtime = core.sessions[cid].controller.active_team
            before = runtime.registry.to_json()
            entered, release = asyncio.Event(), asyncio.Event()

            async def verify(model):
                assert model == SOL
                entered.set()
                await release.wait()

            monkeypatch.setattr(core.menu, "check_saved_speed", verify)
            editing = asyncio.create_task(
                core.call("fusion.authorizeModel", {"id": cid, "model": SOL})
            )
            try:
                await asyncio.wait_for(entered.wait(), 2)
                await core.call("session.close", {"id": cid})
            finally:
                release.set()
            with pytest.raises(WittyFusionError) as refusal:
                await editing
            assert refusal.value.reason == "fusion.team.changed"
            assert refusal.value.sent == "no"
            assert runtime.registry.to_json() == before and not plan.requests
        finally:
            await core.shutdown()

    asyncio.run(go())


def test_archive_sid_lookup_only_recovers_native_devin_identities(tmp_path):
    async def go():
        root = tmp_path / "archive"
        controller = SimpleNamespace(engine="devin", session_id="native-1")

        assert await archive_sid_of(root, controller) is None
        assert not root.exists()
        root.mkdir()
        assert await archive_sid_of(root, controller) is None
        assert list(root.iterdir()) == []

        archive = SessionArchive.create(root)
        archive.enter("devin", "devin", "native-1")
        archive.enter("fusion", "devin", "native-2")
        (root / INDEX_NAME).unlink()
        assert await archive_sid_of(root, controller) == archive.sid
        for session_id in ("native-2", "unregistered", "", None):
            unknown = SimpleNamespace(engine="devin", session_id=session_id)
            assert await archive_sid_of(root, unknown) is None
        other = SimpleNamespace(engine="chatgpt", session_id="native-1")
        assert await archive_sid_of(root, other) is None
        bound = SimpleNamespace(engine="devin", session_id="native-1", archive_sid="kept")
        assert await archive_sid_of(root, bound) == "kept"

        (root / INDEX_NAME).write_bytes(b"not a SQLite database")
        with pytest.raises((sqlite3.Error, ArchiveIOError)):
            await archive_sid_of(root, controller)

    asyncio.run(go())


def test_entering_fusion_from_native_engine_keeps_attachment_confirmation(tmp_path):
    from core.prompt.attachment import text_attachment
    from core.session.turn.record import TurnStatus
    from tests.devin_support import make_engine

    async def go():
        harness = make_engine(tmp_path)
        core, fake, _, _, _ = await ready_core(tmp_path, devin_engine=harness.engine)
        try:
            configure(core)
            await until(lambda: any(m["source"] == "devin" for m in core.catalog.models))
            cid = (
                await core.call(
                    "session.new",
                    {"projectId": str(tmp_path / "proj"), "modelId": "devin:swe-2-high"},
                )
            )["id"]
            original = core.sessions[cid].controller
            turn = original.transcript.new_history_turn(
                "Read these notes",
                attachments=(text_attachment("notes.txt", "Carry these reviewed notes."),),
            )
            turn.status = TurnStatus.DONE
            original.transcript.add_history_turns([turn])
            result = await choose(core, cid, "fusion")
            assert not result["ok"] and result["choose"]["attachments"][0]["name"] == "notes.txt"
            assert core.sessions[cid].controller is original and not fake.requests
            with pytest.raises(AppError):
                await core.call(
                    "session.choose",
                    {"id": cid, "field": "model", "value": "fusion", "attachments": ["missing"]},
                )
            assert core.sessions[cid].controller is original
            picked = [result["choose"]["attachments"][0]["id"]]
            result = await core.call(
                "session.choose",
                {"id": cid, "field": "model", "value": "fusion", "attachments": picked},
            )
            assert result["ok"] and core.sessions[cid].controller is original and not fake.requests
            fake.script(say("Continued with the selected notes."))
            await core.call("session.send", {"id": cid, "text": "Continue"})
            main = core.sessions[cid].controller
            assert main.active_team is not None and main.handoff.files == 1
            await finish_turn(main)
            assert "Carry these reviewed notes." in str(fake.requests[-1]["input"])
        finally:
            await core.shutdown()

    asyncio.run(go())


@pytest.mark.parametrize("active", [False, True], ids=["enter", "leave"])
@pytest.mark.parametrize("blocked", ["running", "queue", "pending-plan", "goal"])
def test_mode_switch_is_blocked_until_idle_with_no_pending_work(tmp_path, active, blocked):
    async def go():
        core, fake, _, _, _ = await ready_core(tmp_path)
        conv = None
        try:
            configure(core)
            cid = (await core.call("session.new", {"projectId": str(tmp_path / "proj")}))["id"]
            conv = core.sessions[cid]
            main = conv.controller
            if active:
                main.team.enable(Policy(SOL, (LUNA,), LUNA))
            if blocked == "running":
                fake.script(("hold", "busy"))
                await core.call("session.send", {"id": cid, "text": "Wait"})
                await until(lambda: bool(fake.requests))
            elif blocked == "queue":
                conv.queue.append(SimpleNamespace(id="queued", text="Queued task", attachments=()))
            elif blocked == "pending-plan":
                main.saved.plan = {"status": "pending", "id": "demo-plan", "text": "Inspect"}
            else:
                conv.goals.active = SimpleNamespace(text="Demo goal")
            before = (main.session_id, main.model, len(fake.requests))
            with pytest.raises(AppError):
                await choose(core, cid, LUNA if active else "fusion")
            assert before == (main.session_id, main.model, len(fake.requests))
            assert (main.active_team is not None) is active
        finally:
            if conv is not None:
                conv.queue.clear()
                conv.goals.active = None
                conv.controller.saved.plan = {}
            fake.release("busy")
            await core.shutdown()

    asyncio.run(go())


@pytest.mark.parametrize("active", [False, True], ids=["enter", "leave"])
def test_mode_save_failure_restores_model_mode_and_retained_configuration(
    tmp_path, monkeypatch, active
):
    async def go():
        core, fake, _, _, _ = await ready_core(tmp_path)
        store = core.chatgpt.sessions
        try:
            configure(core)
            cid = (
                await core.call(
                    "session.new",
                    {"projectId": str(tmp_path / "proj"), "modelId": SOL, "fusion": active},
                )
            )["id"]
            conv = core.sessions[cid]
            main = conv.controller
            fake.script(say("Persist this turn before switching modes."))
            assert (await core.call("session.send", {"id": cid, "text": "Inspect the inventory."}))[
                "ok"
            ]
            await finish_turn(main)
            if conv.controller.team.title.task is not None:
                await conv.controller.team.title.task
            native = main.session_id
            archived = store.load(native)
            assert archived is not None and [turn.status for turn in archived.turns] == ["done"]
            assert conv.in_history and bool(archived.fusion) is active
            before = (
                main.model,
                main.reasoning,
                deepcopy(main.saved.fusion),
                deepcopy(main.saved.origin),
            )
            runtimes = (main.active_team, main.paused_team)
            requests = (len(fake.requests), len(fake.fake.title_requests))
            writes = []
            disk_error = OSError("Simulated disk failure")

            def fail_save(snapshot):
                writes.append(
                    (
                        snapshot.id,
                        snapshot.model,
                        bool(snapshot.fusion),
                        snapshot.fusion.get("enabled", True),
                    )
                )
                raise disk_error

            # Keep the native model fixed so no source summary can fail before the mode checkpoint.
            with monkeypatch.context() as patch:
                patch.setattr(store, "save", fail_save)
                with pytest.raises(WittyHarnessError) as error:
                    await choose(core, cid, SOL if active else "fusion")
            assert (
                error.value.reason == "harness.checkpoint.write_failed"
                and error.value.__cause__ is disk_error
            )
            assert writes == [(native, before[0], True, not active)]
            assert before == (main.model, main.reasoning, main.saved.fusion, main.saved.origin)
            assert (main.active_team, main.paused_team) == runtimes and (
                main.active_team is not None
            ) is active
            assert store.load(native) == archived
            assert (len(fake.requests), len(fake.fake.title_requests)) == requests
        finally:
            await core.shutdown()

    asyncio.run(go())


def test_empty_draft_can_enter_and_leave_fusion_without_saving(tmp_path, monkeypatch):
    async def go():
        core, fake, _, _, _ = await ready_core(tmp_path)
        store = core.chatgpt.sessions
        save = store.save
        writes = []

        def record_save(snapshot):
            writes.append(snapshot.id)
            save(snapshot)

        monkeypatch.setattr(store, "save", record_save)
        try:
            configure(core)
            cid = (
                await core.call(
                    "session.new", {"projectId": str(tmp_path / "proj"), "modelId": LUNA}
                )
            )["id"]
            main = core.sessions[cid].controller
            native = main.session_id
            for selected, model, active in (("fusion", SOL, True), (LUNA, LUNA, False)):
                assert (await choose(core, cid, selected))["ok"]
                assert (
                    main.model == model.removeprefix("chatgpt:")
                    and (main.active_team is not None) is active
                )
                assert (
                    store.load(native) is None
                    and core.sidebar.snapshot()["projects"][0]["sessionIds"] == []
                )
            await core.call("session.close", {"id": cid})
        finally:
            await core.shutdown()
        assert not writes and store.load(native) is None
        assert not fake.requests and not fake.fake.title_requests

    asyncio.run(go())


def test_fusion_is_not_a_default_model_and_invalid_configuration_does_not_change_the_session(
    tmp_path,
):
    async def go():
        core, fake, _, _, _ = await ready_core(tmp_path)
        try:
            defaults = core.menu.defaults()
            with pytest.raises(AppError):
                await core.call("session.choose", {"field": "model", "value": "fusion"})
            cid = (await core.call("session.new", {"projectId": str(tmp_path / "proj")}))["id"]
            main = core.sessions[cid].controller
            with pytest.raises(WittyFusionError) as refusal:
                await choose(core, cid, "fusion")
            assert refusal.value.reason == "fusion.policy.invalid"
            assert refusal.value.sent == "no"
            configure(core)
            core.settings.fusion_reasoning[SOL] = "max"
            with pytest.raises(WittyFusionError) as refusal:
                await choose(core, cid, "fusion")
            assert refusal.value.reason == "fusion.policy.effort"
            assert refusal.value.sent == "no"
            assert main.active_team is None and main.model == "gpt-6.1-sol" and not fake.requests
            assert core.menu.defaults() == defaults
        finally:
            await core.shutdown()

    asyncio.run(go())


def test_single_turn_after_leaving_fusion_ignores_the_retained_expert_limit(tmp_path):
    async def go():
        core, fake, _, _, _ = await ready_core(tmp_path)
        try:
            configure(core)
            await core.call(
                "settings.set",
                {
                    "key": "fusionSteps",
                    "value": {
                        "min": 1,
                        "max": 1,
                        "minAdaptive": False,
                        "maxAdaptive": False,
                    },
                },
            )
            cid = (
                await core.call(
                    "session.new",
                    {"projectId": str(tmp_path / "proj"), "modelId": SOL, "fusion": True},
                )
            )["id"]
            main = core.sessions[cid].controller
            assert main.active_team is not None
            assert (await choose(core, cid, SOL))["ok"]
            assert (
                main is core.sessions[cid].controller
                and main.active_team is None
                and main.paused_team is not None
            )
            assert (
                not main.send_prompt("not a dispatch", work_order_steps=1)
                and main.execution is None
            )
            fake.script(
                call("list_dir", {"directory_path": "."}), say("Single conversation finished.")
            )
            await core.call("session.send", {"id": cid, "text": "Inspect the project."})
            await finish_turn(main)
            assert len(fake.requests) == 2 and main.saved.turns[-1].status == "done"
            assert main.execution.step_ceiling is None and not main.saved.turns[-1].fusion_outcome
            assert not any(
                t["name"] == "task_push" for t in fake.requests[-1]["tools"] if "name" in t
            )
        finally:
            await core.shutdown()

    asyncio.run(go())
