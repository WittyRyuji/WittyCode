# --------------------------------------------------------------------------
# Info      :   A declaration, resume selection and title reservation each retain their original owner.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Exercise the core entry points without creating a desktop, session runtime or provider.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import asyncio
from unittest.mock import AsyncMock, Mock

from core.fusion.recovery.manual import ManualResume
from core.fusion.team.title_job import TitleJob
from core.fusion.routing.router import TurnDeclaration
from core.harness.command_call import Outcome
from core.prompt.input import user_message
from core.session.record.saved import SavedSession, SavedTurn


def test_parallel_declaration_spends_once_and_cannot_publish_into_another_turn():
    async def scenario():
        declaration = TurnDeclaration()
        owner, later = object(), object()
        release = asyncio.Event()
        started = asyncio.Event()
        calls, commits = [], []

        async def route():
            calls.append(owner)
            started.set()
            await release.wait()
            return Outcome("reviewed")

        declaration.begin(owner)

        def submit():
            return declaration.declare(
                owner,
                "complex",
                "execute",
                route=route,
                opened=lambda: None,
                commit=lambda receipt: commits.append(receipt) or receipt["outcome"],
                current=lambda: True,
            )

        first = asyncio.create_task(submit())
        await started.wait()
        duplicate = asyncio.create_task(submit())
        await asyncio.sleep(0)
        declaration.begin(later)
        release.set()
        a, b = await asyncio.gather(first, duplicate)
        assert a.is_error and a is b and calls == [owner] and not commits
        assert declaration.state(later) is None

    asyncio.run(scenario())


def test_title_reservation_takes_one_attempt_and_rejects_a_changed_turn_or_source():
    async def scenario():
        job, owner = TitleJob(), object()
        generate = AsyncMock()
        job.offer(owner, "model", "source", generate)
        job.verify("model", "other")
        assert job.start(owner, "model") is None
        job.offer(owner, "model", "source", generate)
        assert job.start(object(), "model") is None
        job.offer(owner, "model", "source", generate)
        attempt = job.start(owner, "model")
        assert attempt is not None and job.start(owner, "model") is None
        await attempt
        generate.assert_awaited_once_with()

    asyncio.run(scenario())


def test_unnamed_resume_choices_relabel_without_changing_the_selected_task(desktop_language):
    from core.fusion.recovery.manual import resume_notice
    from desktop.ui.page.viewmodel import prompt_json

    saved = SavedSession("demo", "project")
    for i in range(2):
        saved.items.append(user_message(""))
        saved.turns.append(
            SavedTurn(i, i, i + 1, "interrupted", fusion_task=str(i), fusion_kind="simple")
        )
    resume = ManualResume()
    assert resume.select(saved, "continue", enabled=True, attachments=(), target=None) == (
        True,
        None,
    )
    (card,) = resume.prompts()
    zh = prompt_json(card)["questions"][0]
    assert zh["optionLabels"] == ["1. 简单任务", "2. 简单任务", "全部续作"]
    desktop_language.ui_language = "en-US"
    en = prompt_json(card)["questions"][0]
    assert en["options"] == zh["options"]
    assert en["optionLabels"] == ["1. Simple task", "2. Simple task", "Resume all"]
    send = Mock(return_value=True)
    assert resume.answer(card.id, [str(zh["options"][1])], send=send, schedule=Mock())
    target = send.call_args.kwargs["resume_target"]
    assert target.task == "0"
    assert resume_notice(target).endswith("Original task: 简单任务")


def test_revoking_a_scheduled_resume_does_not_service_the_replacement_batch():
    async def scenario():
        saved = SavedSession("demo", "project")
        for i in range(2):
            saved.items.append(user_message(f"task {i}"))
            saved.turns.append(
                SavedTurn(i, i, i + 1, "interrupted", fusion_task=str(i), fusion_kind="simple")
            )
        resume = ManualResume()

        def choose(schedule):
            assert resume.select(saved, "继续", enabled=True, attachments=(), target=None) == (
                True,
                None,
            )
            (card,) = resume.prompts()
            assert resume.answer(
                card.id, ["recovery.all"], send=Mock(side_effect=AssertionError), schedule=schedule
            )

        service = Mock()
        choose(lambda: resume.schedule(service))
        assert resume.clear()
        choose(lambda: None)
        await asyncio.sleep(0)
        service.assert_not_called()
        send = Mock(return_value=True)
        resume.advance(saved, send)
        send.assert_called_once()
        target = send.call_args.kwargs["resume_target"]
        assert resume.select(saved, "继续", enabled=False, attachments=(), target=target) == (
            False,
            None,
        )

    asyncio.run(scenario())
