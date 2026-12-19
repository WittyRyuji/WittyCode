# --------------------------------------------------------------------------
# Info      :   Factory v2 admission, SDK queued-input withdrawal and native turn settlement.
# Author    :   WittyCode contributors
# Date      :   2026-12-12
# Guide     :   Every peer and session belongs to the managed test work directory.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import asyncio
import json

import pytest

from core.provider.acp.errors import ACPProcessError, ACPRpcError, ACPTimeoutError
from core.provider.contracts import GuardedState
from tests.fakes import until
from tests.test_factory import engine_for, peer_requests


def prompts(root):
    return [row for row in peer_requests(root / "peer") if row.get("method") == "session/prompt"]


def test_sdk_single_withdrawal_keeps_other_inputs_and_the_original_native_turn(tmp_path):
    async def scenario():
        engine, _, project = engine_for(tmp_path, peer="fake_factory_v2.py")
        try:
            controller = await engine.open_new(project)
            assert controller.can_steer and controller.rpc_client.request_cancellation
            assert controller.send_prompt("[hold] original request")
            await until(lambda: controller.history_ready)
            handle, turn = controller.execution, controller.transcript.active_turn
            assert not handle.done() and controller.busy
            assert (await controller.steer("[queued] first SDK input")).ok
            assert (await controller.steer("[queued] second SDK input")).ok
            await until(lambda: len(prompts(tmp_path)) == 3)
            first, second = [block for block in turn.blocks if block.kind == "user" and block.steer]
            assert first.pending and second.pending and first.retractable and second.retractable
            first_rpc = next(
                row for row in prompts(tmp_path) if "first SDK input" in str(row["params"])
            )
            assert await controller.retract_input(first.id)
            await until(lambda: first not in turn.blocks)
            assert controller.take_unadopted() == [("[queued] first SDK input", ())]
            assert controller.take_unadopted() == []
            assert second in turn.blocks and second.pending
            assert controller.execution is handle and controller.busy and not handle.done()
            calls = peer_requests(tmp_path / "peer")
            cancel = next(row for row in calls if row.get("method") == "$/cancel_request")
            assert cancel["params"] == {"requestId": first_rpc["id"]}
            assert not any(row.get("method") == "session/cancel" for row in calls)
            assert (await controller.steer("[finish] finish the current turn")).ok
            assert await handle.wait() == (0, "done")
            assert len(controller.transcript.turns) == 1 and not second.pending
            assert "obsolete" not in str(turn.blocks)
            assert [block.text for block in turn.blocks if block.kind == "text"] == [
                "Factory v2 answer"
            ]
        finally:
            await engine.close_all()

    asyncio.run(scenario())


def test_sdk_admission_wins_retraction_race_without_stopping_the_turn(tmp_path):
    async def scenario():
        engine, _, project = engine_for(tmp_path, peer="fake_factory_v2.py")
        try:
            controller = await engine.open_new(project)
            assert controller.send_prompt("[hold] original")
            await until(lambda: controller.history_ready)
            assert (await controller.steer("[queued] [cancel-race] adopt this input")).ok
            turn = controller.transcript.active_turn
            (block,) = [block for block in turn.blocks if block.kind == "user" and block.steer]
            await until(lambda: len(prompts(tmp_path)) == 2)
            assert block.pending and await controller.retract_input(block.id)
            await until(lambda: not block.pending)
            assert (
                block in turn.blocks
                and block.message_id
                and not block.retractable
                and not block.retracting
            )
            assert not await controller.retract_input(block.id)
            assert any(
                row.get("method") == "$/cancel_request" for row in peer_requests(tmp_path / "peer")
            )
            assert controller.take_unadopted() == [] and controller.busy
            assert (await controller.steer("[finish] done")).ok
            assert await controller.execution.wait() == (0, "done")
            assert not any(
                row.get("method") == "session/cancel" for row in peer_requests(tmp_path / "peer")
            )
        finally:
            await engine.close_all()

    asyncio.run(scenario())


def test_v2_configuration_permission_snapshot_and_native_resume_use_the_actual_wire(tmp_path):
    async def scenario():
        engine, _, project = engine_for(tmp_path, peer="fake_factory_v2.py")
        try:
            controller = await engine.open_new(
                project, model="demo-model", reasoning="high", mode="spec"
            )
            assert controller.reasoning == "high" and controller.live_settings().mode == "spec"
            assert controller.send_prompt("[permission] native command")
            await until(lambda: controller.transcript.pending_prompts())
            (approval,) = controller.transcript.pending_prompts()
            assert controller.answer_permission(approval.id, "allow")
            assert await controller.execution.wait() == (0, "done")
            turn = controller.transcript.turns[-1]
            assert turn.tools["native-command"].status.value == "done"
            assert (
                turn.tools["native-command"].result
                == "synthetic stdout\n\n[Process exited with code 0]"
            )
            assert controller.context.window == 98765
            sid = controller.session_id
            await controller.close()
            restored = await engine.open_saved(project, sid)
            assert [
                block.text
                for turn in restored.transcript.turns
                for block in turn.blocks
                if block.kind == "text"
            ] == ["Factory v2 answer"]
            assert (
                restored.transcript.turns[-1].tools["native-command"].result
                == turn.tools["native-command"].result
            )
            calls = peer_requests(tmp_path / "peer")
            assert any(
                row.get("method") == "session/resume"
                and row["params"]["replayFrom"] == {"type": "start"}
                for row in calls
            )
            assert all(
                row["params"]["type"] == "id"
                for row in calls
                if row.get("method") == "session/set_config_option"
            )
        finally:
            await engine.close_all()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "suffix, expected, status",
    [
        ("", "native tool result", "done"),
        (" [clear-output]", "", "done"),
        (" [cancel-output]", "native tool result", "cancelled"),
    ],
)
def test_v2_tool_output_snapshots_and_terminal_status_survive_native_replay(
    tmp_path, suffix, expected, status
):
    async def scenario():
        engine, _, project = engine_for(tmp_path, peer="fake_factory_v2.py")
        try:
            controller = await engine.open_new(project)
            assert controller.send_prompt("[tool-output] native output" + suffix)
            assert await controller.execution.wait() == (0, "done")
            tool = controller.transcript.turns[-1].tools["native-output"]
            assert (tool.name, tool.result, tool.status.value) == (
                "SyntheticTool",
                expected,
                status,
            )
            sid = controller.session_id
            await controller.close()
            restored = await engine.open_saved(project, sid)
            tool = restored.transcript.turns[-1].tools["native-output"]
            assert (tool.name, tool.result, tool.status.value) == (
                "SyntheticTool",
                expected,
                status,
            )
        finally:
            await engine.close_all()

    asyncio.run(scenario())


def test_batched_sdk_reply_records_admission_before_thought_and_answer(tmp_path, monkeypatch):
    async def scenario():
        engine, _, project = engine_for(tmp_path, peer="fake_factory_v2.py")
        try:
            controller = await engine.open_new(project)
            client = controller.rpc_client
            receive = client._receive
            lines, events = [], []

            def batch(line):
                lines.append(line)
                update = json.loads(line).get("params", {}).get("update", {})
                if update.get("state") == "idle":
                    for buffered in lines:
                        receive(buffered)
                    lines.clear()
                    monkeypatch.setattr(client, "_receive", receive)

            def observe(method, params):
                update = params.get("update", {})
                if update.get("sessionUpdate") in ("agent_thought", "agent_message"):
                    events.append(update["sessionUpdate"])

            monkeypatch.setattr(client, "_receive", batch)
            monkeypatch.setattr(client, "on_notification", observe)
            result = await client.request(
                "session/prompt",
                {
                    "sessionId": controller.session_id,
                    "prompt": [{"type": "text", "text": "[finish] reply in a single batch"}],
                },
                timeout=5,
                on_admitted=lambda _mid: events.append("admitted"),
            )
            assert result["stopReason"] == "end_turn"
            assert list(dict.fromkeys(events)) == ["admitted", "agent_thought", "agent_message"]
        finally:
            await engine.close_all()

    asyncio.run(scenario())


def test_v2_request_timeout_still_covers_native_completion_after_sdk_admission(tmp_path):
    async def scenario():
        engine, _, project = engine_for(tmp_path, peer="fake_factory_v2.py")
        admitted = asyncio.Event()
        try:
            controller = await engine.open_new(project)
            with pytest.raises(ACPTimeoutError) as expired:
                await controller.rpc_client.request(
                    "session/prompt",
                    {
                        "sessionId": controller.session_id,
                        "prompt": [{"type": "text", "text": "[hold] synthetic timeout"}],
                    },
                    timeout=1,
                    on_admitted=lambda _message_id: admitted.set(),
                )
            assert admitted.is_set() and controller.rpc_client.running
            assert expired.value.backend == "factory" and expired.value.sent == "yes"
            await controller.rpc_client.notify(
                "session/cancel", {"sessionId": controller.session_id}
            )
        finally:
            await engine.close_all()

    asyncio.run(scenario())


def test_closing_after_sdk_admission_marks_only_that_request_as_sent(tmp_path):
    async def scenario():
        engine, _, project = engine_for(tmp_path, peer="fake_factory_v2.py")
        try:
            controller = await engine.open_new(project)
            client = controller.rpc_client
            admitted = asyncio.Event()
            pending = asyncio.create_task(
                client.request(
                    "session/prompt",
                    {
                        "sessionId": controller.session_id,
                        "prompt": [{"type": "text", "text": "[hold] original request"}],
                    },
                    on_admitted=lambda _mid: admitted.set(),
                )
            )
            await asyncio.wait_for(admitted.wait(), 10)
            await client.close()
            with pytest.raises(ACPProcessError) as lost:
                await pending
            assert (lost.value.backend, lost.value.sent) == ("factory", "yes")
            with pytest.raises(ACPProcessError) as closed:
                await client.request("session/list", {})
            assert closed.value.sent == "no"
        finally:
            await engine.close_all()

    asyncio.run(scenario())


def test_native_failure_after_admission_does_not_return_an_already_consumed_sdk_input(tmp_path):
    async def scenario():
        engine, _, project = engine_for(tmp_path, peer="fake_factory_v2.py")
        try:
            controller = await engine.open_new(project)
            assert controller.send_prompt("[hold] original request")
            await until(lambda: controller.history_ready)
            assert (await controller.steer("[queued] consumed input")).ok
            turn = controller.transcript.active_turn
            assert (await controller.steer("[fail] fail after SDK admission")).ok
            code, status = await controller.execution.wait()
            assert code != 0 and status != "done"
            assert controller.take_unadopted() == []
            inputs = [block for block in turn.blocks if block.kind == "user" and block.steer]
            assert len(inputs) == 2 and all(
                not block.pending and not block.retractable for block in inputs
            )
        finally:
            await engine.close_all()

    asyncio.run(scenario())


def test_guarded_v2_withdrawal_waits_for_sdk_receipt_and_does_not_cancel_main(tmp_path):
    async def scenario():
        engine, _, project = engine_for(tmp_path, peer="fake_factory_v2.py")
        profile = engine.guarded_profile
        runner = profile.create_runner(GuardedState())
        tasks, rejected = [], []
        try:
            await runner.start_process(
                profile,
                root=tmp_path / "private",
                cwd=project,
                environment=profile.environment,
                configuration={},
            )
            saved = await runner.open_session(project, [], {}, replace_empty=True)
            await runner.configure("demo-model", "high", mode=profile.mode)
            main = asyncio.create_task(
                runner.run_prompt(
                    saved,
                    instructions="SYNTHETIC_ROLE",
                    sections={},
                    bridge="",
                    tool_index="",
                    prior="",
                    sent="[hold] original guarded request",
                )
            )
            tasks.append(main)
            await until(lambda: len(prompts(tmp_path)) == 1)
            pending = asyncio.create_task(
                runner.steer(
                    sent="[queued] guarded input",
                    input_id="guarded-input",
                    on_rejected=rejected.append,
                )
            )
            tasks.append(pending)
            await until(lambda: len(prompts(tmp_path)) == 2)
            assert await runner.retract_input("guarded-input")
            assert await pending is None and rejected == [None]
            assert not main.done()
            finishing = asyncio.create_task(runner.steer(sent="[finish] guarded turn"))
            tasks.append(finishing)
            assert (await main)[0]["stopReason"] == "end_turn"
            assert (await finishing)["stopReason"] == "end_turn"
            assert not any(
                row.get("method") == "session/cancel" for row in peer_requests(tmp_path / "peer")
            )
        finally:
            await runner.close_process()
            await asyncio.gather(*tasks, return_exceptions=True)
            await engine.close_all()

    asyncio.run(scenario())


@pytest.mark.parametrize("checkpoint_error", [False, True])
def test_completed_sdk_turn_does_not_accept_late_steering_while_admission_is_settling(
    tmp_path, checkpoint_error
):
    async def scenario():
        engine, _, project = engine_for(tmp_path, peer="fake_factory_v2.py")
        profile = engine.guarded_profile
        runner = profile.create_runner(GuardedState())
        admitted, release = asyncio.Event(), asyncio.Event()
        tasks, rejected = [], []
        failure = ACPRpcError(-32099, "Synthetic receipt checkpoint failure", backend="factory")

        async def checkpoint(message_id):
            assert message_id
            admitted.set()
            await release.wait()
            if checkpoint_error:
                raise failure

        try:
            await runner.start_process(
                profile,
                root=tmp_path / "private",
                cwd=project,
                environment=profile.environment,
                configuration={},
            )
            saved = await runner.open_session(project, [], {}, replace_empty=True)
            main = asyncio.create_task(
                runner.run_prompt(
                    saved,
                    instructions="SYNTHETIC_ROLE",
                    sections={},
                    bridge="",
                    tool_index="",
                    prior="",
                    sent="[hold] original guarded request",
                )
            )
            tasks.append(main)
            await until(lambda: len(prompts(tmp_path)) == 1)
            finishing = asyncio.create_task(
                runner.steer(
                    sent="[finish] complete this native turn",
                    input_id="finishing-input",
                    on_admitted=checkpoint,
                    on_rejected=rejected.append,
                )
            )
            tasks.append(finishing)
            await admitted.wait()
            await until(lambda: not runner.state.client.turn_active(saved["session"]))
            assert not main.done()
            assert runner.steer(sent="late input for the next turn") is None
            assert len(prompts(tmp_path)) == 2
            release.set()
            assert (await main)[0]["stopReason"] == "end_turn"
            if checkpoint_error:
                with pytest.raises(ACPRpcError) as caught:
                    await finishing
                assert caught.value is failure
            else:
                assert (await finishing)["stopReason"] == "end_turn"
            assert rejected == []
        finally:
            release.set()
            await runner.close_process()
            await asyncio.gather(*tasks, return_exceptions=True)
            await engine.close_all()

    asyncio.run(scenario())
