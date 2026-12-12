# --------------------------------------------------------------------------
# Info      :   A goal goes on, is accepted or waits for the user from what each turn verifiably did.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-06
# Guide     :   Synthetic turns only; the application, not the model's words alone, decides the next round.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""A goal goes on, is accepted or waits for the user from what each turn verifiably did."""

from __future__ import annotations

from types import SimpleNamespace

from core.prompt.interaction import APPROVAL_OPTIONS
from core.session.goal import goal as goals
from core.session.state import SessionState
from core.session.turn.record import (
    ErrorBlock,
    PermissionPrompt,
    PromptStatus,
    TextBlockView,
    ToolItem,
    ToolStatus,
    Turn,
    TurnStatus,
)


def tool(ident, name="run_tests", *, error=False, result="ok"):
    return ToolItem(
        ident,
        ident,
        name,
        "execute",
        input={"command": "pytest"},
        status=ToolStatus.ERROR if error else ToolStatus.DONE,
        result=result,
        is_error=error,
    )


def turn(text="", tools=(), *, status=TurnStatus.DONE, blocks=(), prompts=()):
    found = Turn(f"t{id(tools)}{text}", status=status)
    found.blocks = [*blocks, TextBlockView("x", text=text)] if text else list(blocks)
    found.tools = {item.id: item for item in tools}
    found.prompts = list(prompts)
    return found


def controller(*turns, team=None):
    return SimpleNamespace(
        transcript=SimpleNamespace(turns=list(turns)),
        state=SessionState.READY,
        reply_committed=lambda _turn: True,
        active_team=team,
    )


def started(text="make the tests pass"):
    run = goals.GoalRun()
    run.active = goals.Goal(text)
    return run


def test_two_working_rounds_go_on_and_a_verified_done_is_accepted_once():
    run = started()
    first = controller(turn("Fixed one.", [tool("a", result="1 failed")]))
    step = run.after_turn(first, require_receipt=True)
    assert step.prompt and not step.notice and run.active.status == goals.CONTINUE
    second = controller(turn("Fixed another.", [tool("b", result="0 failed")]))
    assert run.after_turn(second, require_receipt=True).prompt and run.active.rounds == 2
    done = controller(turn("All green.\nGOAL: DONE", [tool("c", result="passed")]))
    step = run.after_turn(done, require_receipt=True)
    assert step.finished and "已验收" in step.notice and run.active.status == goals.ACCEPTED
    assert run.after_turn(done, require_receipt=True) == goals.Step(), (
        "the same terminal state reported again sends nothing"
    )


def test_a_done_mark_after_a_failed_check_is_not_accepted_but_checked_again():
    run = started()
    claimed = controller(turn("Done.\nGOAL: DONE", [tool("a", error=True, result="2 failed")]))
    step = run.after_turn(claimed, require_receipt=True)
    assert step.prompt and not step.finished and "未被接受" in step.note
    assert run.active.status == goals.CONTINUE


def test_one_recoverable_failure_is_followed_by_another_round_a_second_waits_for_the_user():
    run = started()
    broken = ErrorBlock("e1", "connection reset", recoverable=True)
    first = controller(turn(status=TurnStatus.FAILED, blocks=[broken]))
    step = run.after_turn(first, require_receipt=True)
    assert step.prompt and "可恢复" in step.note and run.active.reason == "retry"
    again = controller(turn(status=TurnStatus.FAILED, blocks=[ErrorBlock("e2", "reset", True)]))
    step = run.after_turn(again, require_receipt=True)
    assert not step.prompt and run.active.status == goals.NEEDS_USER
    assert run.active.reason == "failed"


def test_an_unrecoverable_failure_or_a_dead_session_never_goes_on():
    run = started()
    fatal = controller(turn(status=TurnStatus.FAILED, blocks=[ErrorBlock("e", "bad key")]))
    assert not run.after_turn(fatal, require_receipt=True).prompt
    assert run.active.reason == "failed"
    run = started()
    dead = controller(turn(status=TurnStatus.FAILED, blocks=[ErrorBlock("e", "lost", True)]))
    dead.state = SessionState.DEAD
    assert not run.after_turn(dead, require_receipt=True).prompt


def test_a_manual_stop_ends_the_goal_and_keeps_it_for_an_explicit_resume():
    run = started()
    stopped = controller(turn("Half way", status=TurnStatus.INTERRUPTED))
    step = run.after_turn(stopped, require_receipt=True)
    assert not step.prompt and "停止" in step.notice
    assert run.active.status == goals.NEEDS_USER and run.active.reason == "stopped"
    saved = {}
    store = SimpleNamespace(raw=saved, write=lambda data: saved.update(data))
    run.pause(store)
    resumed = goals.GoalRun.requested("resume", SimpleNamespace(raw=saved))
    assert resumed.status == goals.CONTINUE and resumed.rounds == run.last.rounds


def test_a_declined_or_unanswered_permission_waits_for_the_user():
    for status, selected in ((PromptStatus.ANSWERED, "cancel"), (PromptStatus.EXPIRED, None)):
        run = started()
        asked = PermissionPrompt(
            "p", ("a",), (), APPROVAL_OPTIONS, status=status, selected=selected
        )
        refused = controller(turn("Could not write.", [tool("a")], prompts=[asked]))
        step = run.after_turn(refused, require_receipt=True)
        assert not step.prompt and run.active.reason == "permission"
    run = started()
    allowed = PermissionPrompt(
        "p", ("a",), (), APPROVAL_OPTIONS, status=PromptStatus.ANSWERED, selected="proceed_once"
    )
    assert run.after_turn(
        controller(turn("Wrote it.", [tool("a")], prompts=[allowed])), require_receipt=True
    ).prompt


def test_an_exhausted_budget_stops_the_goal_and_is_never_raised_here():
    def exhausted():
        raise RuntimeError("The Fusion token budget is exhausted")

    team = SimpleNamespace(budget=SimpleNamespace(check=exhausted))
    run = started()
    step = run.after_turn(
        controller(turn("Progress.", [tool("a")]), team=team), require_receipt=True
    )
    assert not step.prompt and "预算" in step.notice and run.active.reason == "budget"


def test_rounds_that_repeat_the_same_verifiable_results_stop_for_lack_of_progress():
    run = started()
    for index in range(goals.STALE):
        same = controller(turn("Still failing.", [tool(f"r{index}", result="3 failed")]))
        assert run.after_turn(same, require_receipt=True).prompt
    last = controller(turn("Still failing.", [tool("final", result="3 failed")]))
    step = run.after_turn(last, require_receipt=True)
    assert not step.prompt and run.active.reason == "no_progress"


def test_an_unsaved_turn_neither_accepts_nor_continues():
    run = started()
    unsaved = controller(turn("Done.\nGOAL: DONE", [tool("a")]))
    unsaved.reply_committed = lambda _turn: False
    step = run.after_turn(unsaved, require_receipt=True)
    assert not step.prompt and run.active.reason == "receipt"


def test_old_checkpoints_load_and_a_new_one_keeps_the_state():
    assert goals.Goal.from_json({"text": "x", "rounds": 2, "idle": 1}) == goals.Goal("x", 2, 1)
    held = goals.Goal("x", 3, status=goals.NEEDS_USER, reason="budget")
    assert goals.Goal.from_json(held.to_json()) == held
    assert goals.Goal.from_json({"text": "x", "status": "whatever"}) is None


def test_a_goal_sent_first_waits_for_its_new_session_and_refuses_a_closed_one():
    import asyncio

    from core.session.goal.execution import GoalExecution

    async def go():
        source = SimpleNamespace(state=SessionState.OPENING)
        session = SimpleNamespace(controller=source)
        owner = {"session": session}
        execution = GoalExecution(
            SimpleNamespace(for_handle=lambda _handle: owner["session"]),
            None,
            apply_pending=None,
            mode=None,
            spawn=None,
            changed=None,
            unconfirmed=None,
            titled=None,
            released=None,
        )

        async def connect():
            await asyncio.sleep(0.1)
            source.state = SessionState.READY

        asyncio.get_running_loop().create_task(connect())
        assert await execution._opened(session, source) is source
        source.state, owner["session"] = SessionState.OPENING, None
        try:
            await execution._opened(session, source)
        except goals.GoalRefused:
            return
        raise AssertionError("a closed session must refuse the goal")

    asyncio.run(go())
