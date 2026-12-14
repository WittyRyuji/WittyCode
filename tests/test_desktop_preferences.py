# --------------------------------------------------------------------------
# Info      :   Exercise profile edits without constructing a desktop or a model engine.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Check both persisted settings and the event observed by the page.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import asyncio
from unittest.mock import Mock

import pytest

from desktop.ui.page.cache import Cache
from desktop.setting.preferences import Preferences
from desktop.setting.profile import AppSettings, load_settings
from desktop.setting.storage import StorageSettings
from desktop.ui.media.audio import DesktopAudio
from desktop.ui.service.errors import AppError


def test_failed_settings_write_emits_safe_diagnostics(tmp_path, monkeypatch, caplog):
    emit = Mock()
    panel = Preferences(
        AppSettings(),
        tmp_path / "settings.json",
        Mock(),
        Mock(),
        persist=True,
        recent=str,
        check_speed=pytest.fail,
        find_model=pytest.fail,
        path_changed=None,
        defaults=dict,
        emit=emit,
    )
    monkeypatch.setattr(
        "desktop.setting.preferences.save_settings", Mock(side_effect=OSError(28, "private path"))
    )
    panel.save()
    name, notice = emit.call_args.args
    assert name == "notice" and notice["error"]["ErrorCode"] == 507
    assert notice["error"]["ErrorDetail"] == '{"errno": 28}'
    assert notice["text"] == f"[507] {notice['error']['ErrorMsg']}"
    assert "private path" not in str(notice) + caplog.text


def test_single_chat_and_work_order_edits_are_independent_and_invalid_edits_do_not_commit(tmp_path):
    settings = AppSettings()
    events = []
    audio = DesktopAudio(
        Mock(), enabled=lambda: False, selection=lambda _: "", notice=pytest.fail, offline=True
    )
    path = tmp_path / "settings.json"
    panel = Preferences(
        settings,
        path,
        StorageSettings(settings, tmp_path / "archive", Cache(None), None),
        audio,
        persist=True,
        recent=lambda: "",
        check_speed=pytest.fail,
        find_model=pytest.fail,
        path_changed=None,
        defaults=dict,
        emit=lambda *event: events.append(event),
    )
    edit = panel.commands["settings.set"]
    bounds = {"min": 1, "max": 1, "minAdaptive": False, "maxAdaptive": False}
    initial = settings.max_steps
    assert asyncio.run(edit({"key": "fusionSteps", "value": bounds}))["maxSteps"] == initial
    view = asyncio.run(edit({"key": "maxSteps", "value": 175}))
    saved = load_settings(path)
    assert saved.fusion_steps_max == view["fusionStepsMax"] == 1
    assert saved.max_steps == view["maxSteps"] == 175
    assert events[-1] == ("settings", {"settings": view})
    before = path.read_bytes()
    for bad in (
        {},
        {"key": "maxSteps"},
        {"key": "maxSteps", "value": True},
        {"key": "fusionSteps", "value": {**bounds, "min": 2}},
    ):
        with pytest.raises(AppError):
            asyncio.run(edit(bad))
    assert panel.view() == view and len(events) == 2 and path.read_bytes() == before


def test_closed_audio_neither_validates_nor_plays_stale_requests():
    platform = Mock()
    audio = DesktopAudio(
        platform, enabled=lambda: True, selection=pytest.fail, notice=pytest.fail, offline=False
    )
    audio.closed = True
    audio.notify("complete")
    assert asyncio.run(audio.preview({"kind": "question"})) == {"ok": False}
    platform.play_sound.assert_not_called()
