# --------------------------------------------------------------------------
# Info      :   Devin sessions against the fake `devin acp`: turns, approvals, steering, stop…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Devin sessions against the fake `devin acp`: turns, approvals, steering, stop, crash and reconnect, history, settings."""

from __future__ import annotations

import asyncio

from core.prompt.attachment import image_attachment, pdf_attachment, text_attachment
from core.prompt.elicitation import DENY, OPEN
from core.provider.acp import session as devin_controller
from core.provider.acp import turn as devin_turn
from core.provider.acp.session import AcpSession
from core.prompt.handoff import build_handoff
from core.session.state import LiveSettings, SessionState
from core.session.turn.record import (
    ActivityBlock,
    ErrorBlock,
    NoticeBlock,
    PromptStatus,
    TextBlockView,
    ThinkingEntry,
    ToolStatus,
    TurnStatus,
    UserBlock,
)
from core.session.view.transcript import Transcript
from core.session.meter.token_count import Tokens
from desktop.ui.session.presentation import status_label
from tests.devin_support import finish_turn, make_engine, run, until
from tests.support import tiny_png


async def opened(harness, project, **options) -> AcpSession:
    controller = await harness.engine.open_new(project, **options)
    assert controller.state is SessionState.READY, controller.last_error
    return controller


async def pending_prompt(controller: AcpSession):
    await until(lambda: controller.transcript.pending_prompts())
    (prompt,) = controller.transcript.pending_prompts()
    return prompt


def tools_of(turn):
    return [
        entry
        for block in turn.blocks
        if isinstance(block, ActivityBlock)
        for entry in block.entries
        if hasattr(entry, "tool_use_id")
    ]


def text_of(turn) -> str:
    return "".join(block.text for block in turn.blocks if isinstance(block, TextBlockView))


# ---------------------------------------------------------------------------------------------- a turn


def test_shared_session_uses_the_injected_runtime_identity_for_an_actual_turn(tmp_path):
    from dataclasses import replace
    from core.provider.sources import Source

    async def scenario():
        harness = make_engine(tmp_path)
        profile = replace(
            harness.engine.session_profile,
            source=Source(
                "native-test",
                "native-test",
                "native-test:",
                "nt:",
                "source.native-test",
                "Native test agent",
            ),
        )
        harness.engine.session_profile = profile
        harness.engine.models.profile = profile
        controller = await opened(harness, tmp_path, model="swe-2-high")
        assert isinstance(controller, AcpSession)
        assert controller.profile is profile
        assert controller.engine == "native-test" and controller.profile.name == "Native test agent"
        turn = await finish_turn(controller, "[full] exercise the shared session")
        assert turn.status is TurnStatus.DONE and text_of(turn) == "I will look around. All done."
        assert len(harness.requests("session/prompt")) == 1

    run(scenario())


def test_a_full_turn_becomes_text_thinking_and_tools(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path)
        events: list[tuple[str, str]] = []
        harness.engine.add_listener(lambda c, kind: events.append((kind, c.state.value)))
        controller = await opened(
            harness, tmp_path, model="swe-2-high", reasoning="high", autonomy="code"
        )
        assert (
            controller.session_id
            and controller.model == "swe-2-high"
            and controller.engine == "devin"
        )
        assert ("state", "opening") in events and ("state", "ready") in events
        turn = await finish_turn(controller, "[full] fix it")
        assert turn.status is TurnStatus.DONE and controller.state is SessionState.READY
        assert [type(block) for block in turn.blocks] == [
            UserBlock,
            ActivityBlock,
            TextBlockView,
            ActivityBlock,
            TextBlockView,
        ]
        user, thinking_group, lead, tools_group, answer = turn.blocks
        assert user.text == "[full] fix it" and user.handoff is None
        (thinking,) = thinking_group.entries
        assert (
            isinstance(thinking, ThinkingEntry)
            and thinking.text == "Thinking about it."
            and thinking.complete
            and thinking.duration == 0.012
        )
        assert lead.text == "I will look around. " and not lead.streaming
        assert answer.text == "All done." and not answer.streaming
        execute, create, edit, grep = tools_group.entries
        assert (execute.name, execute.input["command"], execute.status) == (
            "Execute",
            "echo hi",
            ToolStatus.DONE,
        )
        assert execute.input["timeout"] == 20000 and execute.progress == "line 1\nline 2"
        assert (
            execute.result == "line 1\nline 2\n\n[Process exited with code 1]"
        )  # (Droid's marker, so the page shows the code)
        assert (create.name, create.status) == ("Create", ToolStatus.DONE) and create.input[
            "file_path"
        ].endswith("new.txt")
        assert create.diffs[0].is_new_file and create.diffs[0].added == 1
        assert (edit.name, edit.status) == ("Edit", ToolStatus.DONE)
        (diff,) = edit.diffs
        assert (diff.added, diff.removed) == (1, 1)
        assert (grep.name, grep.input, grep.result) == (
            "Grep",
            {"pattern": "beta", "path": str(tmp_path)},
            "new.txt",
        )
        assert controller.title == "[full] fix it"
        assert status_label(controller) == "就绪" and not controller.busy
        assert ("state", "running") in events and events[-1][1] == "ready"

    run(scenario())


def test_the_cost_of_a_prompt_is_its_turn_stats_keyed_by_the_user_message(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path)
        controller = await opened(harness, tmp_path)
        assert controller.usage is None and controller.usage_series() == {}
        first = await finish_turn(controller, "[full] one")
        assert first.output_tokens == 50, (
            "what the prompt wrote: its turn stats, which come before the answer to the prompt"
        )
        ((key, tokens),) = controller.usage_series().items()
        assert key.startswith("turn:msg-")
        # input is what was not read from the cache: (1000 - 200) + (1500 - 900); output 20 + 30; the cache reads 200 + 900
        assert tokens == Tokens(1400, 50, None, 1100)
        second = await finish_turn(controller, "second")
        assert second.output_tokens == 12
        series = controller.usage_series()
        assert len(series) == 2 and series[key] == tokens  # (the first figure never changes)
        assert controller.usage == Tokens(1400 + 900, 50 + 12, None, 1100 + 300)
        # the context is the last model call and the window the one the model has
        assert (controller.context.used, controller.context.window, controller.context.model) == (
            1212,
            262000,
            "swe-2-high",
        )

    run(scenario())


def test_nonterminal_acp_receipts_never_complete_the_turn_or_repeat_its_preface(
    tmp_path, monkeypatch
):
    async def scenario():
        controller = await opened(make_engine(tmp_path), tmp_path)
        submit = controller.delivery.submit
        receipts = iter(
            (
                {"stopReason": "max_tokens"},
                {"stopReason": "refusal"},
                {},
                {"stopReason": "end_turn"},
            )
        )

        async def finish_with_receipt(client, sid, prompt, **options):
            await submit(client, sid, prompt, **options)
            return next(receipts)

        monkeypatch.setattr(controller.delivery, "submit", finish_with_receipt)
        for expected in (TurnStatus.INTERRUPTED,) * 3 + (TurnStatus.DONE,):
            controller.preface = "One-use context."
            turn = await finish_turn(controller, "Inspect the sample.")
            assert turn.status is expected and not controller.preface
            assert controller.state is SessionState.READY

    run(scenario())


def test_an_answer_and_a_title_come_back_in_pieces(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path)
        controller = await opened(harness, tmp_path)
        assert controller.title == "新会话"
        turn = await finish_turn(controller, "hello there")
        assert text_of(turn) == "echo: hello there"
        assert controller.title == "hello there" and controller.transcript.title == "hello there"
        assert controller.active_at >= controller.opened_at

    run(scenario())


def test_the_sessions_share_one_process_and_do_not_hear_each_other(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path)
        first = await opened(harness, tmp_path)
        second = await opened(harness, tmp_path)
        assert len(harness.clients) == 1 and first.session_id != second.session_id
        assert first.send_prompt("[slow] first") and second.send_prompt("second")
        await until(lambda: second.state is SessionState.READY)
        assert (
            text_of(second.transcript.turns[-1]) == "echo: second"
            and first.state is SessionState.RUNNING
        )
        assert "second" not in text_of(first.transcript.turns[-1])
        await first.interrupt()

    run(scenario())


def test_a_failed_prompt_is_a_failed_turn_and_the_session_goes_on(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path)
        controller = await opened(harness, tmp_path)
        turn = await finish_turn(controller, "[fail] now")
        assert turn.status is TurnStatus.FAILED and controller.state is SessionState.READY
        errors = [b for b in turn.blocks if isinstance(b, ErrorBlock)]
        assert [e.message for e in errors] == ["Devin [502] 原生后端返回 RPC 错误"]
        assert controller.history_ready and len(harness.requests("session/prompt")) == 1
        turn = await finish_turn(controller, "again")
        assert turn.status is TurnStatus.DONE and text_of(turn) == "echo: again"

    run(scenario())


# ---------------------------------------------------------------------------------------------- settings


def test_the_settings_asked_for_are_applied_to_a_new_session(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path)
        controller = await opened(
            harness, tmp_path, model="claude-opus-5-5-medium", reasoning="max", autonomy="full"
        )
        assert controller.live_settings() == LiveSettings(
            "claude-opus-5-5-medium", "max", "full", "auto"
        )
        sent = [(p["configId"], p["value"]) for p in harness.requests("session/set_config_option")]
        assert sent == [("model", "claude-opus-5-5-medium"), ("thought_level", "max")]
        assert [p["modeId"] for p in harness.requests("session/set_mode")] == ["bypass"]
        assert harness.state()["sessions"][controller.session_id]["mode"] == "bypass"
        plain = await opened(harness, tmp_path)  # (the defaults of the account: nothing to apply)
        assert plain.live_settings() == LiveSettings("swe-2-high", "high", "code", "auto")
        assert len(harness.requests("session/set_config_option")) == 2

    run(scenario())


def test_a_model_the_account_refuses_is_said_and_the_default_is_used(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path)
        controller = await opened(harness, tmp_path, model="no-such-model")
        assert controller.model == "swe-2-high" and controller.selection.requested == "swe-2-high"
        notes = [
            b.text
            for turn in controller.transcript.turns
            for b in turn.blocks
            if isinstance(b, NoticeBlock)
        ]
        assert len(notes) == 1 and "no-such-model" in notes[0]

    run(scenario())


def test_settings_change_while_the_session_is_open(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path)
        controller = await opened(
            harness, tmp_path, model="claude-opus-5-5-medium", reasoning="high"
        )
        changes: list[str] = []
        controller.add_listener(lambda c, kind: changes.append(kind))
        # choosing a model resets the level to that model's own, then the level asked for is set
        assert await controller.update_settings(model="glm-5-2", reasoning="max")
        assert (controller.model, controller.reasoning) == (
            "glm-5-2",
            "max",
        ) and "settings" in changes
        assert controller.transcript.model == "glm-5-2"
        assert await controller.update_settings(model="adaptive")
        assert (controller.model, controller.reasoning) == (
            "adaptive",
            "",
        )  # (no thought level for this one)
        assert await controller.update_settings(autonomy="plan")
        assert (
            controller.autonomy == "plan"
            and harness.state()["sessions"][controller.session_id]["mode"] == "plan"
        )
        assert not await controller.update_settings(autonomy="godmode")
        assert controller.autonomy == "plan"
        assert not await controller.update_settings(model="no-such-model")
        assert controller.model == "adaptive"
        notes = [
            b.text for b in controller.transcript.turns[-1].blocks if isinstance(b, NoticeBlock)
        ]
        assert any("godmode" in note for note in notes) and any(
            "设置更新失败" in note for note in notes
        )

    run(scenario())


def test_a_change_made_by_devin_itself_is_followed(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path)
        controller = await opened(harness, tmp_path, autonomy="code")
        controller._on_update({"sessionUpdate": "current_mode_update", "currentModeId": "smart"})
        assert controller.autonomy == "smart"
        controller._on_update({"sessionUpdate": "current_mode_update", "currentModeId": "mystery"})
        assert controller.autonomy == "smart"

    run(scenario())


# ---------------------------------------------------------------------------------------------- approvals


def test_a_command_waits_for_an_answer_and_runs_when_allowed(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path)
        controller = await opened(harness, tmp_path, autonomy="code")
        assert controller.send_prompt("[approve] clean")
        prompt = await pending_prompt(controller)
        assert [o.value for o in prompt.options] == [
            "allow_once",
            "allow_session",
            "allow_always",
            "switch_bypass",
            "cancel",
        ]
        assert prompt.options[0].label == "允许（仅此一次）" and prompt.options[0].tone == "primary"
        assert (
            prompt.options[1].label
            == "允许，本会话内同类操作不再询问：allow `rm` commands (this session)"
        )
        assert (
            prompt.options[4].label == "拒绝"
            and prompt.options[4].tone == "danger"
            and prompt.options[4].original == "Reject"
        )
        (action,) = prompt.actions
        assert (action.kind, action.title, action.command, action.reason) == (
            "execute",
            "运行命令",
            "rm -rf build",
            "Write(proj)",
        )
        item = controller.transcript.turns[-1].tools[prompt.tool_use_ids[0]]
        assert (
            item.status is ToolStatus.AWAITING_PERMISSION
            and status_label(controller) == "等待你的确认"
        )
        assert controller.answer_permission(prompt.id, "allow_once")
        assert not controller.answer_permission(prompt.id, "allow_once")  # (a late second click)
        await until(lambda: controller.state is SessionState.READY)
        turn = controller.transcript.turns[-1]
        assert text_of(turn).endswith("approved: allow_once") and item.status is ToolStatus.DONE
        assert item.decision == "allow_once" and prompt.status is PromptStatus.ANSWERED
        (answer,) = [m for m in harness.answers() if "result" in m]
        assert answer["result"] == {"outcome": {"outcome": "selected", "optionId": "allow_once"}}

    run(scenario())


def test_refusing_answers_with_the_reject_option_devin_offered(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path)
        controller = await opened(harness, tmp_path, autonomy="code")
        controller.send_prompt("[approve] clean")
        prompt = await pending_prompt(controller)
        assert controller.answer_permission(prompt.id, "cancel")
        await until(lambda: controller.state is SessionState.READY)
        turn = controller.transcript.turns[-1]
        (item,) = [t for t in tools_of(turn) if t.name == "Execute"]
        assert text_of(turn).endswith("rejected: reject_once")
        assert item.decision == "cancel" and item.status in (ToolStatus.CANCELLED, ToolStatus.ERROR)
        assert [m["result"] for m in harness.answers() if "result" in m] == [
            {"outcome": {"outcome": "selected", "optionId": "reject_once"}}
        ]

    run(scenario())


def test_switching_to_bypass_from_a_prompt_changes_the_permission_level(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path)
        controller = await opened(harness, tmp_path, autonomy="code")
        controller.send_prompt("[approve] clean")
        prompt = await pending_prompt(controller)
        assert controller.answer_permission(prompt.id, "switch_bypass")
        await until(lambda: controller.state is SessionState.READY)
        assert controller.autonomy == "full" and text_of(controller.transcript.turns[-1]).endswith(
            "approved: switch_bypass"
        )
        assert controller.live_settings().autonomy == "full"

    run(scenario())


def test_stopping_with_a_question_open_answers_it_cancelled(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path)
        controller = await opened(harness, tmp_path, autonomy="code")
        controller.send_prompt("[approve] clean")
        prompt = await pending_prompt(controller)
        await controller.interrupt()
        assert controller.state is SessionState.READY and prompt.status is PromptStatus.EXPIRED
        assert [m["result"] for m in harness.answers() if "result" in m] == [
            {"outcome": {"outcome": "cancelled"}}
        ]

    run(scenario())


def test_what_the_running_turn_has_cost_so_far_is_known_before_the_prompt_s_figure(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path)
        controller = await opened(harness, tmp_path)
        controller.send_prompt("[slow] wait")
        await until(lambda: controller.usage_pending() is not None)
        assert controller.usage_pending() == Tokens(900, 10, None, 100), (
            "the call so far: input without the cache, output, cache read"
        )
        assert controller.usage_series() == {}, (
            "not booked: Devin gives the prompt's own figure when the turn ends"
        )
        await controller.interrupt()
        await until(lambda: controller.state is SessionState.READY)
        assert controller.usage_pending() is None
        await harness.engine.close_all()

    run(scenario())


def test_devin_may_ask_questions_and_the_answers_go_back_to_it(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path)
        controller = await opened(harness, tmp_path, autonomy="code")
        (init,) = harness.requests("initialize")
        assert init["clientCapabilities"]["elicitation"] == {"form": {}, "url": {}}, (
            "Devin asks only a client that says it can show questions"
        )
        controller.send_prompt("[ask] pick one")
        prompt = await pending_prompt(controller)
        first, second = prompt.questions
        from desktop.ui.page.viewmodel import prompt_json

        assert prompt_json(prompt)["who"] == "Devin", (
            "the engine that asked, not the app displaying the card"
        )
        assert (
            first.question.startswith("Which way?")
            and first.options == ("fast", "safe")
            and not first.multi_select
        )
        assert second.options == ("tests", "docs") and second.multi_select
        assert controller.answer_question(prompt.id, ["safe", ["tests", "docs"]])
        assert not controller.answer_question(prompt.id, ["fast", []]), "a late second answer"
        await until(lambda: controller.state is SessionState.READY)
        turn = controller.transcript.turns[-1]
        assert text_of(turn).endswith(
            'answered: {"action": "accept", "content": {"approach": "safe", "extras": ["tests", "docs"]}}'
        )
        controller.send_prompt("[ask] again")
        prompt = await pending_prompt(controller)
        assert controller.answer_question(prompt.id, None)
        await until(lambda: controller.state is SessionState.READY)
        assert text_of(controller.transcript.turns[-1]).endswith(
            'answered: {"action": "cancel"}'
        ), "skipping is cancel"
        await harness.engine.close_all()

    run(scenario())


def test_a_devin_form_does_not_repeat_its_description_and_keeps_the_actual_asker(tmp_path):
    async def scenario():
        from desktop.ui.page.viewmodel import prompt_json

        harness = make_engine(tmp_path)
        controller = await opened(harness, tmp_path, autonomy="code")
        try:
            controller.send_prompt("[slow] wait")
            question = "如何处理这份演示配置？"
            request = {
                "sessionId": controller.session_id,
                "mode": "form",
                "message": question,
                "requestedSchema": {
                    "type": "object",
                    "properties": {
                        "config": {
                            "type": "string",
                            "title": "配置文件",
                            "description": question,
                            "enum": ["保留", "移除"],
                        },
                    },
                    "required": ["config"],
                },
            }
            waiting = asyncio.ensure_future(
                harness.engine.endpoints.request(
                    harness.clients[0], "elicitation/create", request, "form1"
                )
            )
            prompt = await pending_prompt(controller)
            shown = prompt_json(prompt)
            assert shown["who"] == "Devin"
            assert shown["questions"] == [
                {
                    "topic": "配置文件",
                    "question": question,
                    "options": ["保留", "移除"],
                    "multiSelect": False,
                }
            ]
            assert controller.answer_question(prompt.id, ["保留"])
            assert await waiting == {"action": "accept", "content": {"config": "保留"}}
            await controller.interrupt()
        finally:
            await harness.engine.close_all()

    run(scenario())


def test_a_page_devin_asks_to_open_is_opened_only_with_consent_and_an_unknown_request_is_declined(
    tmp_path,
):
    async def scenario():
        harness = make_engine(tmp_path)
        controller = await opened(harness, tmp_path, autonomy="code")
        engine, client = harness.engine, harness.clients[0]
        controller.send_prompt("[slow] wait")
        await until(
            lambda: controller.state is SessionState.RUNNING
            and controller.transcript.active_turn is not None
        )
        request = {
            "sessionId": controller.session_id,
            "mode": "url",
            "message": "Sign in",
            "url": "https://example.com/connect",
            "elicitationId": "e1",
        }
        agreed = asyncio.ensure_future(
            engine.endpoints.request(client, "elicitation/create", request, "x1")
        )
        prompt = await pending_prompt(controller)
        assert "https://example.com/connect" in prompt.questions[0].question, (
            "the full address is shown before consent"
        )
        assert controller.answer_question(prompt.id, [OPEN])
        assert await agreed == {"action": "accept"} and harness.opened == [
            "https://example.com/connect"
        ]
        refused = asyncio.ensure_future(
            engine.endpoints.request(
                client, "elicitation/create", {**request, "elicitationId": "e2"}, "x2"
            )
        )
        prompt = await pending_prompt(controller)
        assert controller.answer_question(prompt.id, [DENY])
        assert await refused == {"action": "decline"} and len(harness.opened) == 1
        odd = await engine.endpoints.request(
            client,
            "elicitation/create",
            {"sessionId": controller.session_id, "mode": "telepathy", "message": "?"},
            "x3",
        )
        assert odd == {"action": "decline"}
        assert any(
            "不会显示的提问" in block.text
            for block in controller.transcript.turns[-1].blocks
            if isinstance(block, NoticeBlock)
        )
        await controller.interrupt()
        await until(lambda: controller.state is SessionState.READY)
        late = await engine.endpoints.request(
            client, "elicitation/create", {**request, "elicitationId": "e3"}, "x4"
        )
        assert late == {"action": "decline"}, "no turn to show it in"
        await harness.engine.close_all()

    run(scenario())


def test_an_approval_for_a_session_nobody_shows_is_cancelled(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path)
        controller = await opened(harness, tmp_path)
        engine = harness.engine
        client = harness.clients[0]
        assert await engine.endpoints.request(
            client, "session/request_permission", {"sessionId": "unknown"}, 1
        ) == {"outcome": {"outcome": "cancelled"}}
        try:
            await engine.endpoints.request(
                client, "fs/read_text_file", {"sessionId": controller.session_id}, 2
            )
        except Exception as error:
            assert error.rpc_code == -32601 and error.code == 502 and error.backend == "devin"
        else:
            raise AssertionError("an unknown request must be refused")

    run(scenario())


# ---------------------------------------------------------------------------------------------- steering and stopping


def test_reserved_steer_keeps_the_turn_alive_before_its_task_starts(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path)
        controller = await opened(harness, tmp_path)
        release = asyncio.Event()
        spawn = controller.spawn

        def delayed(request):
            async def deliver():
                await release.wait()
                await request

            return spawn(deliver())

        assert controller.send_prompt("first reserved prompt")
        controller.spawn = delayed
        try:
            assert (await controller.steer("reserved follow-up")).ok
        finally:
            controller.spawn = spawn
        turn = controller.transcript.turns[-1]
        await until(lambda: controller.prompt_turn.pending == 1)
        assert controller.state is SessionState.RUNNING
        assert len(harness.requests("session/prompt")) == 1
        release.set()
        await until(lambda: controller.state is SessionState.READY)
        assert controller.transcript.turns == [turn] and turn.status is TurnStatus.DONE
        assert "reserved follow-up" in text_of(turn)
        assert len(harness.requests("session/prompt")) == 2
        assert controller.prompt_turn.pending == 0

    run(scenario())


def test_late_unsent_steer_returns_its_input_without_settling_the_new_turn(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path)
        controller = await opened(harness, tmp_path)
        release = asyncio.Event()
        spawn = controller.spawn
        delayed_task = None

        def delayed(request):
            nonlocal delayed_task

            async def deliver():
                await release.wait()
                await request

            delayed_task = spawn(deliver())
            return delayed_task

        assert controller.send_prompt("first reserved prompt")
        controller.spawn = delayed
        try:
            assert (await controller.steer("unsent old follow-up")).ok
        finally:
            controller.spawn = spawn
        await until(lambda: controller.prompt_turn.pending == 1)
        previous, turn = controller.prompt_turn, controller._turn
        controller.transcript.abort_turn("Stopped before the follow-up was sent.")
        controller._end_turn(turn, consumed=True)
        assert controller.send_prompt("[slow] new turn")
        await until(lambda: tools_of(controller.transcript.turns[-1]))
        current = controller.prompt_turn
        release.set()
        await delayed_task
        assert current is controller.prompt_turn and current is not previous
        assert current.pending == 1 and not current.closed and previous.pending == 0
        assert controller.state is SessionState.RUNNING
        assert len(harness.requests("session/prompt")) == 2
        assert controller.take_unadopted() == [("unsent old follow-up", ())]
        assert controller.take_unadopted() == []
        await controller.interrupt()

    run(scenario())


def test_a_message_said_to_a_running_turn_is_merged_into_it(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path)
        controller = await opened(harness, tmp_path)
        assert controller.send_prompt("[slow] wait")
        await until(lambda: tools_of(controller.transcript.turns[-1]))
        outcome = await controller.steer("go ahead")
        assert outcome.ok
        turn = controller.transcript.turns[-1]
        steers = [b for b in turn.blocks if isinstance(b, UserBlock) and b.steer]
        assert [(b.text, b.pending) for b in steers] == [
            ("go ahead", False)
        ]  # (nothing to wait for: Devin took it in)
        await until(lambda: controller.state is SessionState.READY)
        assert len(controller.transcript.turns) == 1 and turn.status is TurnStatus.DONE
        assert text_of(turn).endswith("got: go ahead")
        assert len(harness.requests("session/prompt")) == 2
        # each prompt cost what its own calls cost, and together they are what the model calls said
        series = controller.usage_series()
        assert sorted(tokens.input_tokens for tokens in series.values()) == [300, 900]
        assert controller.take_unadopted() == []

    run(scenario())


def test_foreign_capability_path_drives_the_shared_native_steering_roundtrip(tmp_path):
    import json
    from dataclasses import replace
    from core.provider.sources import Source

    async def scenario():
        harness = make_engine(
            tmp_path,
            FAKE_DEVIN_CAPABILITIES=json.dumps(
                {
                    "loadSession": True,
                    "native": {"streaming": {"canSteer": True}},
                }
            ),
        )
        profile = replace(
            harness.engine.session_profile,
            source=Source(
                "native-test",
                "native-test",
                "native-test:",
                "nt:",
                "source.native-test",
                "Native test agent",
            ),
            extensions=replace(
                harness.engine.session_profile.extensions,
                steer_capability=("native", "streaming", "canSteer"),
            ),
        )
        harness.engine.session_profile = harness.engine.models.profile = profile
        controller = await opened(harness, tmp_path)
        assert controller.can_steer and controller.engine == "native-test"
        assert controller.send_prompt("[slow][lag] wait")
        await until(lambda: tools_of(controller.transcript.turns[-1]))
        turn, handle = controller.transcript.turns[-1], controller.execution
        assert (await controller.steer("go ahead")).ok
        assert controller.execution is handle
        await until(lambda: len(controller.usage_series()) == 2)
        await handle.wait()
        assert controller.transcript.turns == [turn] and turn.status is TurnStatus.DONE
        assert text_of(turn).endswith("got: go ahead")
        requests = harness.requests("session/prompt")
        assert len(requests) == 2 and {request["sessionId"] for request in requests} == {
            controller.session_id
        }
        assert controller.take_unadopted() == []

    run(scenario())


def test_missing_steering_declaration_keeps_the_message_available_for_the_next_turn(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path, FAKE_DEVIN_CAPABILITIES='{"loadSession":true}')
        controller = await opened(harness, tmp_path)
        assert not controller.can_steer
        assert controller.send_prompt("[slow] wait")
        await until(lambda: tools_of(controller.transcript.turns[-1]))
        outcome = await controller.steer("next message")
        assert not outcome.ok and not outcome.over
        assert len(harness.requests("session/prompt")) == 1
        await controller.interrupt()
        ended = await controller.steer("next message")
        assert ended.over
        turn = await finish_turn(controller, "next message")
        assert turn.status is TurnStatus.DONE and text_of(turn) == "echo: next message"
        assert len(harness.requests("session/prompt")) == 2

    run(scenario())


def test_the_turn_is_over_when_every_prompt_sent_to_it_has_been_answered(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path)
        controller = await opened(harness, tmp_path)
        assert controller.send_prompt("[slow][lag] wait")
        await until(lambda: tools_of(controller.transcript.turns[-1]))
        assert (await controller.steer("go ahead")).ok
        await until(
            lambda: len(controller.usage_series()) == 2
        )  # (both prompts' figures are in: the answers follow)
        await asyncio.sleep(0.15)
        assert controller.state is SessionState.RUNNING, (
            "the first answer is not the end of the turn: the second is still to come"
        )
        await until(lambda: controller.state is SessionState.READY)
        assert controller.transcript.turns[-1].status is TurnStatus.DONE and text_of(
            controller.transcript.turns[-1]
        ).endswith("got: go ahead")

    run(scenario())


def test_saying_something_to_a_session_that_is_not_running_is_not_a_steer(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path)
        controller = await opened(harness, tmp_path)
        outcome = await controller.steer("hello")
        assert not outcome.ok and outcome.over
        controller.send_prompt("[slow] wait")
        await until(lambda: tools_of(controller.transcript.turns[-1]))
        assert (await controller.steer("   ")).reason == "steer.empty"
        controller.transcript.mark_stopping()
        assert (await controller.steer("late")).reason == "steer.stopping"
        controller.transcript.clear_stopping()
        await controller.interrupt()

    run(scenario())


def test_uncertain_steer_is_not_returned_or_resent_and_original_prompt_keeps_running(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path)
        controller = await opened(harness, tmp_path)
        controller.send_prompt("[slow] wait")
        turn = controller.transcript.turns[-1]
        await until(lambda: tools_of(turn))
        assert (await controller.steer("[fail] uncertain")).ok
        await until(
            lambda: any("无法确认引导" in b.text for b in turn.blocks if isinstance(b, NoticeBlock))
        )
        assert controller.state is SessionState.RUNNING and not controller.take_unadopted()
        assert len(harness.requests("session/prompt")) == 2
        await controller.interrupt()

    run(scenario())


def test_a_steer_the_process_refuses_goes_back_to_the_user(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path)
        controller = await opened(harness, tmp_path)
        controller.send_prompt("[slow] wait")
        await until(lambda: tools_of(controller.transcript.turns[-1]))
        kinds: list[str] = []
        controller.add_listener(lambda c, kind: kinds.append(kind))
        outcome = await controller.steer("[reject] nope")
        assert outcome.ok
        await until(lambda: controller.take_unadopted.__self__._unadopted)  # the refusal arrives
        assert "steer" in kinds
        assert controller.take_unadopted() == [("[reject] nope", ())]
        turn = controller.transcript.turns[-1]
        assert not [b for b in turn.blocks if isinstance(b, UserBlock) and b.steer]
        assert controller.state is SessionState.RUNNING
        await controller.interrupt()
        assert any("引导没有送达" in b.text for b in turn.blocks if isinstance(b, NoticeBlock))

    run(scenario())


def test_stopping_a_turn_ends_it_as_stopped_and_still_counts_what_it_used(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path)
        controller = await opened(harness, tmp_path)
        controller.send_prompt("[slow] wait")
        await until(
            lambda: tools_of(controller.transcript.turns[-1])
            and controller.usage_series() == {}
            and controller._calls
        )
        task = asyncio.ensure_future(controller.interrupt())
        await until(
            lambda: controller.transcript.turns[-1].stopping
            or controller.state is SessionState.READY
        )
        await task
        turn = controller.transcript.turns[-1]
        assert (
            turn.status is TurnStatus.INTERRUPTED
            and controller.state is SessionState.READY
            and not turn.stopping
        )
        assert harness.requests("session/cancel") == [{"sessionId": controller.session_id}]
        # a stopped turn reports no figures of its own: the one model call it made is what is counted
        ((key, tokens),) = controller.usage_series().items()
        assert tokens == Tokens(900, 10, None, 100)
        (tool,) = tools_of(turn)
        assert tool.status is ToolStatus.CANCELLED or tool.status is ToolStatus.ERROR
        turn = await finish_turn(controller, "after")
        assert text_of(turn) == "echo: after"

    run(scenario())


def test_a_stop_that_is_not_honoured_ends_the_turn_here(tmp_path, monkeypatch):
    async def scenario():
        monkeypatch.setattr(devin_turn, "INTERRUPT_GRACE_SECONDS", 0.3)
        harness = make_engine(tmp_path)
        controller = await opened(harness, tmp_path)
        controller.send_prompt("[stuck] wait")
        await until(lambda: tools_of(controller.transcript.turns[-1]))
        await controller.interrupt()
        turn = controller.transcript.turns[-1]
        assert controller.state is SessionState.READY and turn.status is TurnStatus.INTERRUPTED
        assert any("停止超时" in b.text for b in turn.blocks if isinstance(b, NoticeBlock))
        assert not controller.send_prompt("Do not mix with late notifications")
        other = await opened(harness, tmp_path)
        assert (
            text_of(await finish_turn(other, "Independent binding")) == "echo: Independent binding"
        )
        assert len(harness.requests("session/prompt")) == 2

    run(scenario())


def test_closing_a_running_session_cancels_it(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path)
        controller = await opened(harness, tmp_path)
        controller.send_prompt("[slow] wait")
        await until(lambda: tools_of(controller.transcript.turns[-1]))
        await controller.close()
        assert controller.state is SessionState.CLOSED and harness.engine.controllers == []
        assert harness.requests("session/cancel") and harness.requests("session/close") == [
            {"sessionId": controller.session_id}
        ]
        assert controller.transcript.turns[-1].status is TurnStatus.INTERRUPTED

    run(scenario())


# ---------------------------------------------------------------------------------------------- crash and reconnect


def test_a_dead_process_leaves_a_session_that_reconnects(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path)
        controller = await opened(harness, tmp_path)
        await finish_turn(controller, "before")
        controller.send_prompt("[crash] now")
        await until(lambda: controller.state is SessionState.DEAD)
        turn = controller.transcript.turns[-1]
        assert turn.status is TurnStatus.FAILED
        errors = [b for b in turn.blocks if isinstance(b, ErrorBlock)]
        assert (
            errors
            and errors[-1].recoverable
            and "重新连接" in errors[-1].message
            and "退出码 3" in errors[-1].message
        )
        assert not controller.send_prompt("nothing")
        turns_before = len(controller.transcript.turns)
        await controller.reconnect()
        assert controller.state is SessionState.READY and len(harness.clients) == 2
        assert (
            len(controller.transcript.turns) == turns_before
        )  # (the replay is not shown a second time)
        assert controller.transcript.turns[0].user_block.text == "before"
        assert all(
            b.resolved
            for t in controller.transcript.turns
            for b in t.blocks
            if isinstance(b, ErrorBlock) and b.recoverable
        )
        turn = await finish_turn(controller, "after")
        assert text_of(turn) == "echo: after"

    run(scenario())


def test_the_session_comes_back_with_the_settings_it_had(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path)
        controller = await opened(
            harness, tmp_path, model="claude-opus-5-5-medium", reasoning="high", autonomy="smart"
        )
        controller.send_prompt("[crash] now")
        await until(lambda: controller.state is SessionState.DEAD)
        await controller.reconnect()
        assert controller.live_settings() == LiveSettings(
            "claude-opus-5-5-medium", "high", "smart", "auto"
        )

    run(scenario())


def test_reconnecting_cannot_fall_back_to_an_unconfirmed_model_or_replay_the_prompt(
    tmp_path, monkeypatch
):
    from core.provider.acp.ordered import OrderedRpcClient

    async def scenario():
        harness = make_engine(tmp_path)
        controller = await opened(harness, tmp_path, model="claude-opus-5-5-medium")
        kept = controller.live_settings()
        controller.send_prompt("[crash] once")
        await until(lambda: controller.state is SessionState.DEAD)
        original = OrderedRpcClient.request
        selections = []

        async def wrong_model(client, method, params, **kwargs):
            if method == "session/set_config_option" and params["configId"] == "model":
                selections.append(params["value"])
                return {}  # No confirmation of the original model.
            result = await original(client, method, params, **kwargs)
            if method == "session/load":
                for option in result["configOptions"]:
                    if option.get("id") == "model":
                        option["currentValue"] = "adaptive"
            return result

        with monkeypatch.context() as patch:
            patch.setattr(OrderedRpcClient, "request", wrong_model)
            await controller.reconnect()
        assert selections == [kept.model]
        assert controller.state is SessionState.DEAD and controller.rpc_client is None
        assert controller.live_settings() == kept and "未确认原模型" in controller.last_error
        assert not controller.send_prompt("must not be sent")
        await controller.reconnect()
        assert controller.state is SessionState.READY and controller.live_settings() == kept
        assert len(harness.requests("session/prompt")) == 1

    run(scenario())


# ---------------------------------------------------------------------------------------------- saved sessions


def test_a_saved_session_comes_back_with_its_history(tmp_path):
    async def scenario():
        first = make_engine(tmp_path)
        original = await opened(first, tmp_path, model="claude-opus-5-5-medium", autonomy="smart")
        await finish_turn(original, "[full] one")
        await finish_turn(original, "two")
        live_turns = len(original.transcript.turns)
        live_series = original.usage_series()
        session_id = original.session_id
        title = original.title
        await first.engine.close_all()
        second = make_engine(tmp_path, home=first.home)
        listed = await second.engine.list_sessions(tmp_path)
        assert [s.id for s in listed] == [session_id] and listed[0].title == "[full] one"
        reopened = await second.engine.open_saved(tmp_path, session_id, title=listed[0].title)
        assert reopened.state is SessionState.READY, reopened.last_error
        turns = reopened.transcript.turns
        assert len(turns) == live_turns == 2
        full, plain = turns
        assert [type(b) for b in full.blocks] == [
            UserBlock,
            ActivityBlock,
            TextBlockView,
            ActivityBlock,
            TextBlockView,
        ]
        assert (
            full.user_block.text == "[full] one"
            and full.status is TurnStatus.DONE
            and full.from_history
        )
        names = [(t.name, t.status) for t in tools_of(full)]
        assert names == [
            ("Execute", ToolStatus.DONE),
            ("Create", ToolStatus.DONE),
            ("Edit", ToolStatus.DONE),
            ("Grep", ToolStatus.DONE),
        ]
        execute, create, edit, _ = tools_of(full)
        assert execute.input["command"] == "echo hi" and execute.result.endswith(
            "[Process exited with code 1]"
        )
        assert create.diffs[0].is_new_file and (edit.diffs[0].added, edit.diffs[0].removed) == (
            1,
            1,
        )
        assert text_of(full) == "I will look around. All done."
        assert text_of(plain) == "echo: two" and plain.user_block.text == "two"
        assert full.duration is not None and full.started_at is not None
        # the settings are the session's own
        assert reopened.live_settings() == LiveSettings(
            "claude-opus-5-5-medium", "medium", "smart", "auto"
        )
        assert reopened.title == title
        # what each prompt cost is under the same names as when it ran, with the same figures: counted once
        assert reopened.usage_series() == live_series
        assert (reopened.context.used, reopened.context.window) == (1212, 1000000)
        turn = await finish_turn(reopened, "three")
        assert text_of(turn) == "echo: three" and len(reopened.transcript.turns) == 3
        assert len(reopened.usage_series()) == 3

    run(scenario())


def test_a_steered_turn_comes_back_as_one_turn_with_the_steer_in_it(tmp_path):
    async def scenario():
        first = make_engine(tmp_path)
        original = await opened(first, tmp_path)
        original.send_prompt("[slow] wait")
        await until(lambda: tools_of(original.transcript.turns[-1]))
        await original.steer("go ahead")
        await until(lambda: original.state is SessionState.READY)
        series, session_id = original.usage_series(), original.session_id
        await first.engine.close_all()
        second = make_engine(tmp_path, home=first.home)
        reopened = await second.engine.open_saved(tmp_path, session_id)
        (turn,) = reopened.transcript.turns
        steers = [b for b in turn.blocks if isinstance(b, UserBlock) and b.steer]
        assert [(b.text, b.pending) for b in steers] == [("go ahead", False)]
        assert turn.user_block.text == "[slow] wait" and text_of(turn).endswith("got: go ahead")
        assert reopened.usage_series() == series

    run(scenario())


def test_a_stopped_turn_comes_back_without_figures_of_its_own(tmp_path):
    async def scenario():
        first = make_engine(tmp_path)
        original = await opened(first, tmp_path)
        original.send_prompt("[slow] wait")
        await until(lambda: tools_of(original.transcript.turns[-1]))
        await original.interrupt()
        await finish_turn(original, "next")
        session_id = original.session_id
        counted = original.usage_series()
        await first.engine.close_all()
        second = make_engine(tmp_path, home=first.home)
        reopened = await second.engine.open_saved(tmp_path, session_id)
        assert len(reopened.transcript.turns) == 2
        # the stopped prompt reported nothing, so only the second prompt's figure is in the replay (a series that is
        # missing is not a series that went down: the conversation's total keeps what it counted)
        assert len(counted) == 2 and len(reopened.usage_series()) == 1
        assert set(reopened.usage_series().items()) <= set(counted.items())

    run(scenario())


def test_a_session_that_cannot_be_loaded_is_dead_with_the_reason(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path)
        controller = await harness.engine.open_saved(tmp_path, "no-such-session", title="gone")
        assert (
            controller.state is SessionState.DEAD and "no-such-session" not in controller.last_error
        )
        assert controller.last_error == "Devin [502] 原生后端返回 RPC 错误"
        assert controller.title == "gone"
        errors = [
            b for t in controller.transcript.turns for b in t.blocks if isinstance(b, ErrorBlock)
        ]
        assert errors and errors[0].recoverable

    run(scenario())


def test_opening_a_session_that_is_open_returns_it(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path)
        controller = await opened(harness, tmp_path)
        assert await harness.engine.open_saved(tmp_path, controller.session_id) is controller

    run(scenario())


# ---------------------------------------------------------------------------------------------- handoff and attachments


def test_a_handed_over_conversation_goes_with_the_first_message_only(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path)
        transcript = Transcript()
        earlier = transcript.start_turn("what is 2+2")
        transcript.finish_turn(earlier, TurnStatus.DONE)
        handoff = build_handoff(transcript.turns, window_tokens=100000)
        controller = await harness.engine.open_new(tmp_path, transcript=transcript, handoff=handoff)
        assert controller.state is SessionState.READY and controller.handoff is handoff
        turn = await finish_turn(controller, "and 3+3?")
        (sent,) = [p for p in harness.requests("session/prompt")]
        first = sent["prompt"][0]["text"]
        assert (
            first.startswith(handoff.prefix)
            and first.endswith("and 3+3?")
            and "what is 2+2" in first
        )
        assert turn.user_block.text == "and 3+3?" and turn.user_block.handoff == (
            handoff.carried,
            handoff.truncated,
        )
        assert controller.handoff is None  # (the session has the earlier text now)
        await finish_turn(controller, "next")
        assert harness.requests("session/prompt")[-1]["prompt"][0]["text"] == "next"

    run(scenario())


def test_attachments_go_as_blocks_and_pictures_are_checked_against_the_model(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path)
        controller = await opened(harness, tmp_path, model="swe-2-high")
        await harness.engine.list_models()
        picture = image_attachment("shot.png", tiny_png(), "image/png")
        note = text_attachment("notes.txt", "remember the milk")
        assert controller.attachment_problem([picture, note]) is None
        turn = await finish_turn(controller, "look", [picture, note])
        (sent,) = harness.requests("session/prompt")
        blocks = sent["prompt"]
        assert [b["type"] for b in blocks] == ["text", "image", "text"] and blocks[0][
            "text"
        ] == "look"
        assert blocks[1]["mimeType"] == "image/png" and blocks[1]["data"]
        assert (
            blocks[2]["text"].startswith('<attachment name="notes.txt"')
            and "remember the milk" in blocks[2]["text"]
        )
        assert [a.name for a in turn.user_block.attachments] == ["shot.png", "notes.txt"]
        assert text_of(turn) == "echo: look (+2 more)"
        # a model without pictures refuses them before anything is sent; a PDF without words cannot go at all
        await controller.update_settings(model="glm-5-2")
        assert controller.attachment_problem([picture]).reason == "input.attachments.images"
        scan = pdf_attachment("scan.pdf", b"%PDF-1.4", parsed_text="")
        assert controller.attachment_problem([scan]).reason == "input.attachments.pdf"
        assert controller.attachment_problem([note]) is None

    run(scenario())


def test_a_saved_picture_and_file_are_shown_as_attachments_when_the_session_is_reopened(
    desktop_language, tmp_path
):
    async def scenario():
        first = make_engine(tmp_path)
        controller = await opened(first, tmp_path)
        picture = image_attachment("shot.png", tiny_png(), "image/png")
        note = text_attachment("notes.txt", "remember the milk")
        await finish_turn(controller, "look", [picture, note])
        session_id = controller.session_id
        await first.engine.close_all()
        second = make_engine(tmp_path, home=first.home)
        reopened = await second.engine.open_saved(tmp_path, session_id)
        user = reopened.transcript.turns[0].user_block
        assert user.text == "look"
        assert sorted((a.kind, a.name) for a in user.attachments) == [
            ("image", "图片 1"),
            ("text", "notes.txt"),
        ]

    run(scenario())


def test_questions_do_not_exist_in_this_protocol(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path)
        controller = await opened(harness, tmp_path)
        assert controller.answer_question("p1", ["x"]) is False

    run(scenario())
