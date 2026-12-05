# --------------------------------------------------------------------------
# Info      :   Exercise the source binding and the draft menu without a desktop or real backend.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   A late receipt cannot send a prompt, erase another turn or elevate native permissions.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from core.harness import compact, native_summary
from core.harness.switcher import SwitchError
from core.session.preparation import Preparation
from core.session.registry import SessionRegistry
from core.session.state import SessionState
from desktop.core.session.window import SessionWindow
from desktop.setting.binding_models import BindingModels
from desktop.setting.session_choices import SessionChoices
from desktop.ui.platform import AppError


@pytest.mark.parametrize("reason", ["unbound", "busy"])
def test_native_source_rechecks_admission_before_the_internal_prompt(reason):
    async def go():
        log = Mock(turns=[object()])
        source = SimpleNamespace(
            state=SessionState.READY,
            handoff=None,
            transcript=log,
            autonomy="full",
            send_prompt=Mock(),
            interrupt=AsyncMock(),
        )
        current = True

        async def settings(*, autonomy):
            nonlocal current
            assert autonomy == "ask" and not getattr(source, "_switch_summary", False)
            if reason == "unbound":
                current = False
            else:
                source.state = SessionState.RUNNING
            return True

        source.update_settings = AsyncMock(side_effect=settings)
        with pytest.raises(SwitchError):
            await native_summary.summarize(source, 10000, restricted="ask", current=lambda: current)
        source.update_settings.assert_awaited_once()
        source.send_prompt.assert_not_called()
        source.interrupt.assert_not_awaited()
        log.snapshot.assert_not_called()
        log.restore.assert_not_called()

    asyncio.run(go())


def test_source_refreshes_recall_without_overwriting_the_plan_or_publishing_a_refused_update(
    monkeypatch,
):
    from core.prompt import continuation

    async def go():
        note = "one recalled note"
        monkeypatch.setattr(continuation, "recall_for_switch", lambda *_: note)
        source = SimpleNamespace(
            compact_for_switch=AsyncMock(return_value="summary"),
            saved=SimpleNamespace(
                prompt={"old": True},
                compaction={"summary": "summary", "continuity": "approved plan"},
            ),
            manager=SimpleNamespace(memory=None),
            engine="synthetic",
            project="demo",
            transcript=None,
            checkpoints=SimpleNamespace(now=Mock(return_value=True)),
            native_seat=SimpleNamespace(retire_context=AsyncMock()),
        )
        for _ in range(2):
            assert (
                await SessionWindow.summarize_binding(source, 0, current=lambda: True) == "summary"
            )
            record = source.saved.compaction
            view = compact.view_of([], record)
            assert len(view) == compact.synthetic_count(record) == 2
            assert str(view).count(note) == str(view).count("approved plan") == 1
        original = source.saved.compaction
        source.saved.prompt = previous_prompt = {"old": True}
        note = "changed note"
        source.checkpoints.now.return_value = False
        with pytest.raises(SwitchError):
            await SessionWindow.summarize_binding(source, 0, current=lambda: True)
        assert source.saved.compaction is original and source.saved.prompt is previous_prompt
        assert source.native_seat.retire_context.await_count == 2
        source.checkpoints.now.return_value = True
        note = ""
        await SessionWindow.summarize_binding(source, 0, current=lambda: True)
        assert "switchRecall" not in source.saved.compaction and "approved plan" in str(
            compact.view_of([], source.saved.compaction)
        )
        with pytest.raises(SwitchError):
            await SessionWindow.summarize_binding(source, 0, current=lambda: False)
        assert source.compact_for_switch.await_count == 4

    asyncio.run(go())


def test_closed_draft_ignores_a_delayed_menu_choice_without_backend_or_persistence():
    async def go():
        sessions, menu = SessionRegistry(), Mock()
        source = SimpleNamespace(state=SessionState.READY, transcript=None)
        session = SimpleNamespace(
            cid="draft",
            controller=source,
            switching=False,
            preparation=Preparation(),
            selection=Mock(),
        )
        sessions.register(session)

        async def verify(_):
            assert sessions.release(session)
            return Mock()

        menu.verified_target = AsyncMock(side_effect=verify)
        switch, changed = AsyncMock(), Mock()
        bindings = BindingModels(
            sessions,
            menu,
            prompts=Mock(),
            handoff=SimpleNamespace(change=switch),
            changed=changed,
            notice=Mock(),
        )
        flush = Mock()
        choices = SessionChoices(
            bindings,
            carry=Mock(),
            row=Mock(),
            flush=flush,
            closing=lambda: False,
            opening_timeout=1,
        )
        with pytest.raises(AppError):
            await choices.choose({"id": "draft", "field": "model", "value": "chatgpt:demo"})
        session.selection.select.assert_not_called()
        switch.assert_not_awaited()
        changed.assert_not_called()
        flush.assert_not_called()

    asyncio.run(go())
