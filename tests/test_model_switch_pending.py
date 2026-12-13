# --------------------------------------------------------------------------
# Info      :   Model selection is durable intent; only a subsequent send may compact or use it.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-18
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Model selection is durable intent; only a subsequent send may compact or use it."""

from __future__ import annotations

import asyncio
from copy import deepcopy

import pytest

from core.harness.errors import WittyHarnessError
from desktop.ui.service.platform import AppError
from core.prompt.attachment import text_attachment
from tests.app_support import ready_core
from tests.chatgpt_support import finish_turn
from tests.fake_responses import fail, say
from tests.fakes import until

SOL, LUNA = "chatgpt:gpt-6.1-sol", "chatgpt:gpt-6-luna"


async def select(core, cid, model):
    return await core.call("session.choose", {"id": cid, "field": "model", "value": model})


async def conversation(core, fake, tmp_path):
    cid = (await core.call("session.new", {"projectId": str(tmp_path / "proj")}))["id"]
    main = core.sessions[cid].controller
    fake.script(say("Original tool evidence and completed work."))
    await core.call("session.send", {"id": cid, "text": "Inspect inventory constraints"})
    await finish_turn(main)
    return cid, main


def test_explicit_goal_uses_selected_backend_and_does_not_rearm_it(tmp_path):
    async def go():
        core, fake, _, _, _ = await ready_core(tmp_path)
        try:
            cid, main = await conversation(core, fake, tmp_path)
            assert (await select(core, cid, LUNA))["ok"]
            fake.script(say("Summary for the next model."), say("Checked.\nGOAL: DONE"))
            assert (await core.call("session.goal", {"id": cid, "text": "Check inventory"}))["ok"]
            await finish_turn(main)
            conv = core.sessions[cid]
            await until(lambda: conv.goals.active is None)
            assert [r["model"] for r in fake.requests] == [
                "gpt-6.1-sol",
                "gpt-6.1-sol",
                "gpt-6-luna",
            ]
            assert conv.selection.target is None and not main.saved.goal
        finally:
            await core.shutdown()

    asyncio.run(go())


def test_fusion_selection_waits_for_send_and_does_not_create_a_compact_turn(tmp_path):
    async def go():
        core, fake, events, _, _ = await ready_core(tmp_path)
        try:
            core.settings.fusion_main, core.settings.fusion_workers, core.settings.fusion_light = (
                SOL,
                [SOL],
                SOL,
            )
            cid, main = await conversation(core, fake, tmp_path)
            original = deepcopy(main.saved.items)
            fake.script(
                say("SUMMARY: inspected inventory; verify constraints next."),
                say("Continued once."),
            )
            assert (await select(core, cid, "fusion"))["ok"]
            assert len(fake.requests) == 1, "selecting a model must not send a summary request"
            assert main.active_team is None and main.model == "gpt-6.1-sol"
            meta = core.views.metadata(core.sessions[cid])
            assert meta["fusion"] and meta["settings"]["model"] == SOL
            # The Fusion preset is resolved at send time, including changes after selecting the Fusion item.
            core.settings.fusion_main = LUNA
            assert (
                await core.call("session.send", {"id": cid, "text": "Continue with inventory"})
            )["ok"]
            await finish_turn(main)
            assert main.active_team.registry.policy.main == LUNA
            assert [r["model"] for r in fake.requests] == [
                "gpt-6.1-sol",
                "gpt-6.1-sol",
                "gpt-6-luna",
            ]
            assert main.saved.items[: len(original)] == original
            assert [t.user_block.text for t in main.transcript.turns if t.user_block] == [
                "Inspect inventory constraints",
                "Continue with inventory",
            ]
            assert "SUMMARY:" in str(fake.requests[-1]["input"])
            assert not core.sessions[cid].selection.target
            assert all("/compact" not in str(p.get("turns")) for p in events.of("turns"))
        finally:
            await core.shutdown()

    asyncio.run(go())


@pytest.mark.parametrize("outcome", ["failure", "empty", "stop"])
def test_failed_send_keeps_pending_target_draft_attachments_and_history_without_replay(
    tmp_path, outcome
):
    async def go():
        core, fake, _, _, _ = await ready_core(tmp_path)
        try:
            cid, main = await conversation(core, fake, tmp_path)
            before = deepcopy(main.saved.items)
            attachment = text_attachment("notes.txt", "Draft notes")
            core.sessions[cid].composer.attachments.append(attachment)
            fake.script(
                fail("invalid_request", "Summary unavailable")
                if outcome == "failure"
                else say("")
                if outcome == "empty"
                else [("hold", "summary"), *say("Summary")]
            )
            await select(core, cid, LUNA)
            task = asyncio.create_task(
                core.call("session.send", {"id": cid, "text": "Keep this unsent draft"})
            )
            if outcome == "stop":
                await until(lambda: len(fake.requests) == 2)
                await core.call("session.stop", {"id": cid})
            with pytest.raises(AppError if outcome == "stop" else WittyHarnessError) as caught:
                await task
            if outcome != "stop":
                assert caught.value.reason == (
                    "harness.request.failed" if outcome == "failure" else "harness.summary.failed"
                )
                assert "Summary unavailable" not in str(caught.value.to_payload())
            conv = core.sessions[cid]
            assert conv.selection.target["model"] == LUNA
            assert core.views.metadata(conv)["settings"]["model"] == LUNA
            assert main.model == "gpt-6.1-sol" and main.saved.items == before
            assert conv.composer.attachments == [attachment] and not conv.queue
            assert [t.user_block.text for t in main.transcript.turns if t.user_block] == [
                "Inspect inventory constraints"
            ]
            assert len(fake.requests) == 2 and not conv.switching and conv.preparation.task is None
            # No background continuation is allowed after the failure/stop.
            await asyncio.sleep(0.05)
            assert len(fake.requests) == 2
        finally:
            fake.release("summary")
            await core.shutdown()

    asyncio.run(go())


def test_closing_during_handoff_retires_the_binding_without_restoring_to_a_dead_tab(tmp_path):
    async def scenario():
        core, fake, events, _, _ = await ready_core(tmp_path)
        try:
            cid, main = await conversation(core, fake, tmp_path)
            await select(core, cid, LUNA)
            fake.script([("hold", "summary"), *say("Summary")])
            send = asyncio.create_task(
                core.call("session.send", {"id": cid, "text": "Unsent during handoff"})
            )
            await until(lambda: len(fake.requests) == 2)
            events.clear()
            await core.call("session.close", {"id": cid})
            with pytest.raises(AppError):
                await send
            assert cid not in core.sessions and not events.of("restore")
            assert main.state.value == "closed" and len(fake.requests) == 2
            assert main.model == "gpt-6.1-sol" and "Unsent during handoff" not in str(
                main.saved.items
            )
        finally:
            fake.release("summary")
            await core.shutdown()

    asyncio.run(scenario())


@pytest.mark.parametrize("later", ["new-selection", "close"])
def test_late_model_check_cannot_reinstate_a_superseded_selection(tmp_path, monkeypatch, later):
    async def scenario():
        core, fake, _, _, _ = await ready_core(tmp_path)
        started, finish = asyncio.Event(), asyncio.Event()
        try:
            cid, main = await conversation(core, fake, tmp_path)
            conv = core.sessions[cid]
            verify = core.menu.verified_target

            async def delayed(model):
                if model == LUNA:
                    started.set()
                    await finish.wait()
                return await verify(model)

            monkeypatch.setattr(core.menu, "verified_target", delayed)
            pending = asyncio.create_task(select(core, cid, LUNA))
            await asyncio.wait_for(started.wait(), 2)
            if later == "close":
                await core.call("session.close", {"id": cid})
            else:
                assert (await select(core, cid, SOL))["ok"]
            finish.set()
            with pytest.raises(AppError, match="未应用先前的选择"):
                await pending
            assert (
                conv.selection.target is None
                and main.model == "gpt-6.1-sol"
                and len(fake.requests) == 1
            )
        finally:
            finish.set()
            await core.shutdown()

    asyncio.run(scenario())


@pytest.mark.parametrize("later", ["close", "reselect"])
def test_setting_receipt_cannot_modify_closed_or_reselected_intent(tmp_path, monkeypatch, later):
    async def scenario():
        core, fake, _, _, _ = await ready_core(tmp_path)
        entered, release = asyncio.Event(), asyncio.Event()

        async def update(**changes):
            entered.set()
            await release.wait()
            return True

        try:
            cid, main = await conversation(core, fake, tmp_path)
            conv = core.sessions[cid]
            row = "pending-switch:" + conv.row
            assert (await select(core, cid, LUNA))["ok"]
            monkeypatch.setattr(main, "update_settings", update)
            old = asyncio.create_task(
                core.call("session.choose", {"id": cid, "field": "mode", "value": "spec"})
            )
            await asyncio.wait_for(entered.wait(), 2)
            if later == "close":
                await core.call("session.close", {"id": cid})
            else:
                assert (await select(core, cid, SOL))["ok"] and (await select(core, cid, LUNA))[
                    "ok"
                ]
            before = conv.selection.target
            stored = core.history.load(row)
            release.set()
            assert not (await old)["ok"]
            assert conv.selection.target is before and core.history.load(row) == stored
            assert len(fake.requests) == 1
        finally:
            release.set()
            await core.shutdown()

    asyncio.run(scenario())


def test_reselection_replaces_or_cancels_pending_target_without_requests(tmp_path):
    async def go():
        core, fake, _, _, _ = await ready_core(tmp_path)
        try:
            core.settings.fusion_main, core.settings.fusion_workers, core.settings.fusion_light = (
                LUNA,
                [SOL],
                SOL,
            )
            cid, main = await conversation(core, fake, tmp_path)
            await select(core, cid, "fusion")
            await select(core, cid, LUNA)
            assert not core.views.metadata(core.sessions[cid])["fusion"]
            await select(core, cid, SOL)
            assert not core.sessions[cid].selection.target and len(fake.requests) == 1
            fake.script(say("No handoff required."))
            await core.call("session.send", {"id": cid, "text": "Stay with the original model"})
            await finish_turn(main)
            assert len(fake.requests) == 2 and main.model == "gpt-6.1-sol"
        finally:
            await core.shutdown()

    asyncio.run(go())


def test_pending_selection_survives_close_and_reopen_without_automatic_requests(tmp_path):
    async def go():
        core, fake, _, _, _ = await ready_core(tmp_path)
        try:
            cid, main = await conversation(core, fake, tmp_path)
            row = core.sessions[cid].row
            await select(core, cid, LUNA)
            await core.call("session.close", {"id": cid})
            await until(lambda: main.state.value == "closed")
            cid = (
                await core.call(
                    "session.openSaved", {"projectId": str(tmp_path / "proj"), "id": row}
                )
            )["id"]
            conv = core.sessions[cid]
            await until(lambda: conv.controller.state.value == "ready")
            assert conv.selection.target["model"] == LUNA and len(fake.requests) == 1
            assert core.views.metadata(conv)["settings"]["model"] == LUNA
            fake.script(say("SUMMARY: original work completed."), say("Continued after reopen."))
            await core.call("session.send", {"id": cid, "text": "Continue after reopen"})
            await finish_turn(conv.controller)
            assert len(fake.requests) == 3 and not conv.selection.target
        finally:
            await core.shutdown()

    asyncio.run(go())


def test_switch_compaction_can_reuse_an_existing_complete_summary_without_another_request(tmp_path):
    async def go():
        core, fake, _, _, _ = await ready_core(tmp_path)
        try:
            cid, main = await conversation(core, fake, tmp_path)
            main.saved.compaction = {
                "upto": len(main.saved.items),
                "summary": "Existing complete summary.",
                "at": 1,
                "after": 20,
            }
            await select(core, cid, LUNA)
            fake.script(say("Use the complete summary."))
            await core.call("session.send", {"id": cid, "text": "Continue from existing summary"})
            await finish_turn(main)
            assert len(fake.requests) == 2 and fake.requests[-1]["model"] == "gpt-6-luna"
        finally:
            await core.shutdown()

    asyncio.run(go())


def test_pending_state_write_failure_never_accepts_a_message_before_reporting_failure(
    tmp_path, monkeypatch
):
    async def go():
        core, fake, _, _, _ = await ready_core(tmp_path)
        try:
            cid, main = await conversation(core, fake, tmp_path)
            await select(core, cid, LUNA)
            save = core.history.save

            def fail_clear(row, entry):
                if row.startswith("pending-switch:") and entry.get("target") is None:
                    raise OSError("test disk failure")
                return save(row, entry)

            monkeypatch.setattr(core.history, "save", fail_clear)
            fake.script(say("Original constraints summarized."))
            with pytest.raises(AppError, match="消息没有发出"):
                await core.call("session.send", {"id": cid, "text": "Send exactly once"})
            assert core.sessions[cid].selection.target is not None and len(fake.requests) == 2
            assert [t.user_block.text for t in main.transcript.turns if t.user_block] == [
                "Inspect inventory constraints"
            ]
            monkeypatch.setattr(core.history, "save", save)
            fake.script(say("Sent once after the storage recovered."))
            await core.call("session.send", {"id": cid, "text": "Send exactly once"})
            await finish_turn(main)
            assert len(fake.requests) == 3
            assert [t.user_block.text for t in main.transcript.turns if t.user_block].count(
                "Send exactly once"
            ) == 1
        finally:
            await core.shutdown()

    asyncio.run(go())
