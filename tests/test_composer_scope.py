# --------------------------------------------------------------------------
# Info      :   Verify composer ownership and tab-scoped attachment lookup without a window.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Native pickers and transcript images are scoped to the requesting binding.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from core.prompt.attachment import text_attachment
from core.session.binding.registry import SessionRegistry
from core.session.view.transcript import Transcript
from desktop.ui.session import composer
from desktop.ui.session.browse import BrowseSession
from desktop.ui.service.platform import AppError


@pytest.mark.parametrize("language", ["zh-CN", "en-US"])
@pytest.mark.parametrize("key", ["steer.queued", "steer.waiting"])
def test_steer_notices_localize_the_reason_and_its_parameters_once(language, key, monkeypatch):
    from functools import partial
    from core.run_state import SteerOutcome
    from desktop.localization.messages import message

    monkeypatch.setattr(composer, "translate", partial(message, language=language))
    for reason in ("unsupported", "empty", "stopping", "not_started", "attachment"):
        params = {"count": 2} if reason == "attachment" else {}
        notice = composer.steer_notice(
            key, SteerOutcome(False, reason="steer." + reason, params=params)
        )
        assert "steer." not in notice and "{" not in notice
        assert "。。" not in notice and ".." not in notice
        assert ("本轮" if language == "zh-CN" else "this turn") in notice
        if params:
            assert "2" in notice


def register(sessions, cid):
    handle = SimpleNamespace(transcript=Transcript())
    session = SimpleNamespace(
        cid=cid,
        project=cid,
        controller=handle,
        composer=composer.ComposerDraft(),
        inspector=SimpleNamespace(disk=None),
    )
    sessions.register(session)
    return session


def test_closed_or_unknown_tab_never_resolves_the_other_tabs_attachment():
    async def go():
        sessions, platform = SessionRegistry(), Mock()
        owner, other = register(sessions, "inventory"), register(sessions, "notes")
        item = text_attachment("notes.txt", "only in the first tab")
        owner.composer.attachments.append(item)
        panel = composer.ComposerPanel(
            sessions,
            platform,
            describe=Mock(),
            emit=Mock(),
            flush=Mock(),
            notice=Mock(),
            expedite=AsyncMock(),
        )
        platform.full_picture.return_value = "synthetic-picture"
        for cid in (None, other.cid, "closed"):
            assert await panel.full({"id": cid, "attachmentId": item.id}) == {"url": None}
        platform.full_picture.assert_not_called()
        assert await panel.full({"id": owner.cid, "attachmentId": item.id}) == {
            "url": "synthetic-picture"
        }
        assert sessions.release(owner)
        assert await panel.full({"id": owner.cid, "attachmentId": item.id}) == {"url": None}
        platform.full_picture.assert_called_once_with(item)

    asyncio.run(go())


@pytest.mark.parametrize("change", ["close", "rebind"])
def test_late_picker_does_not_read_or_append_after_losing_its_source(change, monkeypatch):
    async def go():
        sessions, platform = SessionRegistry(), Mock()
        owner = register(sessions, "inventory")

        async def pick(_):
            if change == "close":
                assert sessions.release(owner)
            else:
                assert sessions.bind(
                    owner, owner.controller, SimpleNamespace(transcript=Transcript())
                )
            return ["unused.txt"]

        platform.pick_files = AsyncMock(side_effect=pick)
        read, describe = Mock(), Mock()
        monkeypatch.setattr(composer, "load_path", read)
        panel = composer.ComposerPanel(
            sessions,
            platform,
            describe=describe,
            emit=Mock(),
            flush=Mock(),
            notice=Mock(),
            expedite=AsyncMock(),
        )
        with pytest.raises(AppError):
            await panel.pick({"id": owner.cid})
        assert not owner.composer.attachments
        read.assert_not_called()
        describe.assert_not_called()

    asyncio.run(go())


@pytest.mark.parametrize(
    "bad",
    [
        {"text": "  "},
        {"text": 1},
        {"attachmentIds": ["stale"]},
        {"confirmOver": 1},
        {"how": "other"},
    ],
)
def test_rejected_page_input_does_not_promote_a_saved_reader(bad):
    async def go():
        sessions = SessionRegistry()
        source = BrowseSession("project", "devin", "saved", "Record", 1)
        tab = SimpleNamespace(
            cid="reader", controller=source, composer=composer.ComposerDraft(), selection=Mock()
        )
        sessions.register(tab)
        activate, submission = AsyncMock(), SimpleNamespace(send=AsyncMock())
        submit = composer.ComposerSend(
            sessions,
            submission,
            activate=activate,
            show=Mock(),
            changed=Mock(),
            restore=Mock(),
            notice=Mock(),
            closing=lambda: False,
        )
        with pytest.raises(AppError):
            await submit({"id": tab.cid, "text": "continue", **bad})
        activate.assert_not_awaited()
        submission.send.assert_not_awaited()
        assert sessions.for_handle(source) is tab

    asyncio.run(go())
