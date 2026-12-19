# --------------------------------------------------------------------------
# Info      :   The page of a saved ChatGPT Plan conversation (``chatgpt.history``) for turns that…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The page of a saved ChatGPT Plan conversation (``chatgpt.history``) for turns that did not end the ordinary way: cut off
by a crash, stopped at the step limit, with an answer cut short."""

from __future__ import annotations

from core.tool.builtin_tools import builtin_registry
from core.session.record.replay import build_turns
from core.harness.command_call import INTERRUPTED
from core.session.checkpoint.repair import LOST
from core.session.record.saved import SavedSession, SavedTurn
from core.session.turn.record import ToolStatus, TurnStatus
from core.session.view.transcript import Transcript

USER = {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "go"}]}
ANSWER = {
    "type": "message",
    "role": "assistant",
    "content": [{"type": "output_text", "text": "Done."}],
}


def call(call_id: str) -> dict:
    return {
        "type": "function_call",
        "call_id": call_id,
        "name": "shell",
        "arguments": '{"command": "dir"}',
    }


def output(call_id: str, text: str) -> dict:
    return {"type": "function_call_output", "call_id": call_id, "output": text}


def page(items: list[dict], turns: list[SavedTurn], tools: dict | None = None) -> list:
    saved = SavedSession(id="s", project="p", items=items, turns=turns, tools=tools or {})
    return build_turns(Transcript(), builtin_registry(), saved)


def kinds(turn) -> list[str]:
    return [block.kind for block in turn.blocks]


def test_recovery_keeps_native_thought_revisions_in_the_append_only_log():
    import json
    from core.prompt.history import NativeMessages, replayable
    from core.session.checkpoint.repair import recover

    messages = NativeMessages()
    messages.update("thinking", "native-message", "interrupted native thought")
    saved = SavedSession(
        id="native-interrupted",
        project="synthetic",
        items=[USER, *messages.flush()],
        turns=[SavedTurn(0, 10.0, 20.0, "interrupted")],
    )
    before = json.dumps(saved.items)
    assert not recover(saved)
    assert json.dumps(saved.items) == before
    assert replayable(saved.items) == [USER]
    (turn,) = build_turns(Transcript(), builtin_registry(), saved)
    assert turn.status is TurnStatus.INTERRUPTED
    assert "interrupted native thought" in str(turn.blocks)


def test_a_result_that_never_reached_the_disk_is_shown_as_cancelled_whatever_else_the_file_says():
    (turn,) = page(
        [USER, call("c1"), output("c1", LOST)],
        [SavedTurn(0, 10.0, 20.0, "interrupted")],
        tools={"c1": {"status": "done", "diffs": []}},
    )
    (tool,) = turn.tools.values()
    assert tool.status is ToolStatus.CANCELLED and tool.result == LOST


def test_a_stopped_call_is_still_cancelled_and_a_finished_one_done():
    (turn,) = page(
        [
            USER,
            call("c1"),
            output("c1", "Volume in drive D"),
            call("c2"),
            output("c2", INTERRUPTED),
        ],
        [SavedTurn(0, 10.0, 20.0, "interrupted")],
    )
    assert [tool.status for tool in turn.tools.values()] == [ToolStatus.DONE, ToolStatus.CANCELLED]


def test_a_turn_that_is_still_running_in_the_file_is_shown_as_cut_off_not_as_finished():
    (turn,) = page([USER, call("c1")], [SavedTurn(0, 10.0, None, "running")])
    assert turn.status is TurnStatus.INTERRUPTED
    assert next(iter(turn.tools.values())).status is ToolStatus.CANCELLED


def test_the_note_of_a_turn_is_shown_at_its_end_and_limit_and_incomplete_are_finished_turns():
    turns = page(
        [USER, ANSWER, USER, ANSWER, USER, call("c1"), output("c1", LOST)],
        [
            SavedTurn(
                0,
                10.0,
                20.0,
                "limit",
                "",
                "m",
                "这一轮用了 80 步还没结束，先停在这里；可以回复「继续」。",
            ),
            SavedTurn(
                2, 30.0, 40.0, "incomplete", "", "m", "回答太长，被截断了；可以回复「继续」。"
            ),
            SavedTurn(
                4, 50.0, 70.0, "interrupted", "", "m", "WittyCode 在这一轮进行中被关闭或崩溃了"
            ),
        ],
    )
    assert [turn.status for turn in turns] == [
        TurnStatus.DONE,
        TurnStatus.DONE,
        TurnStatus.INTERRUPTED,
    ]
    assert [kinds(turn)[-1] for turn in turns] == ["notice", "notice", "notice"]
    assert [turn.blocks[-1].text[:6] for turn in turns] == ["这一轮用了 ", "回答太长，被", "WittyC"]
    assert turns[2].duration == 20.0


def test_a_turn_without_a_note_gets_no_notice():
    (turn,) = page([USER, ANSWER], [SavedTurn(0, 10.0, 20.0, "done")])
    assert "notice" not in kinds(turn) and turn.status is TurnStatus.DONE
