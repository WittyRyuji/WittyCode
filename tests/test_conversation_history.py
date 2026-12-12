# --------------------------------------------------------------------------
# Info      :   The closed history of an engine switch is durable data, not executable…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-13
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The closed history of an engine switch is durable data, not executable serialization or a disposable cache."""

from __future__ import annotations

import dataclasses
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import Event

import pytest

from core.prompt.attachment import image_attachment
from core.session.record.history import ConversationHistory, prepend
from core.prompt.handoff import build_handoff
from desktop.setting.profile import settings_from_dict, settings_to_dict
from core.session.view.transcript import Transcript
from core.session.turn.record import TurnStatus
from desktop.ui.page.viewmodel import turn_json
from tests.support import tiny_png


def test_history_round_trips_tools_plans_attachments_and_handoff_without_id_collisions(tmp_path):
    transcript = Transcript()
    turn = transcript.start_turn(
        "检查图示", (image_attachment("diagram.png", tiny_png(), "image/png"),)
    )
    transcript.append_thinking(turn, "think", 0, "先看输入边界。")
    transcript.end_text(turn, "answer", 0, "补充校验。")
    item = transcript.ensure_tool(turn, "inspect-input", "read_file")
    transcript.set_tool_input(turn, item, {"file_path": "inventory.py"}, final=True)
    transcript.record_result(turn, item, "输入校验已检查。", False)
    transcript.set_plan(
        turn,
        [
            {"content": "检查输入", "status": "completed"},
            {"content": "补测试", "status": "in_progress"},
        ],
    )
    transcript.finish_turn(turn, TurnStatus.DONE)
    original = turn_json(turn, lambda _: None)
    history = ConversationHistory(tmp_path)
    history.save(
        "dv:segment",
        {"turns": transcript.turns, "ledger": {}, "handoff": build_handoff(transcript.turns)},
    )
    loaded = history.load("dv:segment")
    assert turn_json(loaded["turns"][0], lambda _: None) == original
    assert loaded["turns"][0].user_block.attachments[0].data == tiny_png()
    current = Transcript()
    live = current.start_turn("继续")
    prepend(current, loaded["turns"], "dv:segment")
    prepend(current, loaded["turns"], "dv:segment")
    assert len(current.turns) == 2 and current.turns[-1] is live
    assert len({t.id for t in current.turns}) == 2
    attachment = current.turns[0].user_block.attachments[0]
    assert current.attachment(attachment.id) is attachment
    assert current.active_turn is live


def test_unknown_history_types_are_rejected_without_importing_or_constructing_them(tmp_path):
    history = ConversationHistory(tmp_path)
    history.save("cg:segment", {"turns": []})
    path = history._path("cg:segment")
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["data"] = {"node": "subprocess.Popen", "fields": {"args": ["unused"]}}
    path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises((ValueError, KeyError)):
        history.load("cg:segment")


@pytest.mark.parametrize("row", ["cg:segment", "pending-switch:cg:segment"])
def test_history_reader_and_atomic_writer_share_the_same_io_boundary(tmp_path, monkeypatch, row):
    history = ConversationHistory(tmp_path)
    before, after = {"turns": [], "revision": 1}, {"turns": [], "revision": 2}
    history.save(row, before)
    path = history._path(row)
    opened, release, writing = Event(), Event(), Event()
    original_open = Path.open

    @contextmanager
    def slow_open(target, mode="r", *args, **kwargs):
        with original_open(target, mode, *args, **kwargs) as stream:
            if target == path and mode == "rb":
                opened.set()
                assert release.wait(5)
            yield stream

    def write():
        writing.set()
        history.save(row, after)

    monkeypatch.setattr(Path, "open", slow_open)
    with ThreadPoolExecutor(max_workers=2) as pool:
        reading = pool.submit(history.load, row)
        try:
            assert opened.wait(5)
            writer = pool.submit(write)
            assert writing.wait(5)
            with pytest.raises(TimeoutError):
                writer.result(timeout=0.1)
        finally:
            release.set()
        assert reading.result(timeout=5) == before
        writer.result(timeout=5)
    assert history.load(row) == after


def test_title_and_segment_link_settings_round_trip_and_reject_cycles():
    settings = settings_from_dict(
        {
            "session_links": {
                "cg:a": "dv:b",
                "dv:b": "cg:a",
                "fy:c": "cg:d",
                "bad": "cg:x",
                "cg:self": "cg:self",
                "cg:list": [],
            },
            "session_auto_titles": {"cg:d": "  库存  校验  ", "bad": 1},
        }
    )
    assert settings.session_links == {"fy:c": "cg:d"}
    assert settings.session_auto_titles == {"cg:d": "库存 校验"}
    assert settings_from_dict(settings_to_dict(settings)) == settings
