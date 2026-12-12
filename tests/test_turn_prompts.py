# --------------------------------------------------------------------------
# Info      :   Approval waiters belong to one live turn and precede its change notification.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Use a real transcript and a synchronous observer, without a tool executor.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

from core.prompt.interaction import ActionView, QuestionView
from core.session.view.transcript import Transcript
from core.harness.permissions import ToolApprovals
from core.session.service import TurnQuestions


def test_immediate_card_answer_reaches_the_registered_waiter_once():
    log = Transcript()
    owner = log.start_turn("demo")
    call = SimpleNamespace(call_id="edit")
    tools = SimpleNamespace(action=lambda _: ActionView("edit", "edit", "edit", "change"))
    answers = []

    def changed():
        for prompt in log.pending_prompts():
            answers.extend(prompts.answer_permission(prompt.id, "proceed_once") for _ in range(2))

    prompts = ToolApprovals(log, lambda: owner, changed)
    assert asyncio.run(prompts.permission(call, tools)) == "cancel"  # no tool with this id
    log.ensure_tool(owner, "edit", "edit")
    assert asyncio.run(asyncio.wait_for(prompts.permission(call, tools), 1)) == "proceed_once"
    assert answers == [True, False]


def test_superseded_question_cannot_be_answered_for_the_next_turn():
    async def run():
        log = Transcript()
        owner = log.start_turn("demo")
        prompts = TurnQuestions(log, lambda: owner, Mock())
        task = asyncio.create_task(
            prompts.question(
                SimpleNamespace(call_id="question"),
                (QuestionView(0, "", "Choose", ("A",), False),),
                "model",
            )
        )
        await asyncio.sleep(0)
        (prompt,) = log.pending_prompts()
        owner = None
        assert not prompts.answer_question(prompt.id, ["A"])
        prompts.settle()
        assert await task is None and not log.pending_prompts()

    asyncio.run(run())
