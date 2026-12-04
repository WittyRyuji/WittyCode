# --------------------------------------------------------------------------
# Info      :   Tests of fusion map runtime.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-19
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import threading

import pytest

from desktop.core.fusion import map as project_map
from tests.chatgpt_support import finish_turn
from tests.fake_responses import call, say
from tests.fakes import until
from tests.test_fusion_debate_runtime import _declare
from tests.test_fusion_identity_runtime import _brief, _fusion, _output, _turn

_ACTIVE = ("drive", "brief", "report", "inject", "v3", "map")
pytestmark = pytest.mark.fusion_gates(*_ACTIVE)


def _choose(call_id="choose"):
    return call("choose_map_location", {}, call_id=call_id)


def _delegate(identity="Coder", *, call_id="delegate", **overrides):
    return call("delegate_task", _brief(identity, **overrides), call_id=call_id)


async def _choose_turn(main, fake, selection, *responses):
    fake.script(_declare(), _choose(), *responses, say("Ready."))
    assert main.send_prompt("Choose how to store the project map.")
    await until(lambda: main.transcript.pending_prompts())
    (prompt,) = main.transcript.pending_prompts()
    (question,) = prompt.questions
    assert (
        prompt.tool_call_id == "choose"
        and len(question.options) == 2
        and "项目地图" in question.question
    )
    assert main.answer_question(
        prompt.id, None if selection is None else [question.options[selection]]
    )
    await finish_turn(main)


@pytest.mark.parametrize(("selection", "location"), [(0, "project"), (1, "local"), (None, "local")])
def test_location_is_asked_once_and_skip_defaults_to_local(tmp_path, selection, location):
    async def go():
        async with _fusion(tmp_path, active=_ACTIVE) as (main, fake):
            await _choose_turn(main, fake, selection, _choose("again"))
            assert main._fusion.drive.meta("map_location") == location
            assert location in _output(main, "again") and "update_map_entry" in _output(
                main, "choose"
            )
            assert len(main.transcript.turns[-1].prompts) == 1
            path = main.project / ".witty_map.md"
            if location == "project":
                assert path.read_text(encoding="utf-8") == project_map.render(
                    project_map.ProjectMap(())
                )
            else:
                assert not path.exists()

    asyncio.run(go())


def _records(main):
    fusion = main._fusion
    return {
        item.record.key: item.record
        for item in fusion.drive.candidates(shared=False, retention=fusion.retention())
        if item.record.kind == "map"
    }


def _update(module, *, call_id="update", **fields):
    return call("update_map_entry", {"module": module, **fields}, call_id=call_id)


def test_traits_given_beside_a_module_are_accepted_as_the_projects(tmp_path):
    # Found with a real model: it fills traits in the same call as the module's fields. The call was refused, and the model
    # repeated it twenty times before writing the map file by hand.
    async def go():
        async with _fusion(tmp_path, active=_ACTIVE) as (main, fake):
            await _choose_turn(
                main,
                fake,
                0,
                _update(
                    "stats",
                    paths=["stats.py"],
                    role="Computes statistics.",
                    method="Sorts a copy.",
                    traits="Small Python library.",
                ),
                _update(
                    "stats",
                    paths=[],
                    role="Computes the mean and the median.",
                    method="",
                    traits="",
                    call_id="empty",
                ),
                _update("stats", traits="Standard library only.", call_id="only"),
                _update("traits", traits="Tested with unittest.", call_id="named"),
                _update("stats", paths=[], role="", method="", traits="", call_id="nothing"),
            )
            assert "Updated project map entry: stats." in _output(main, "update")
            assert "replaced the project-wide traits" in _output(
                main, "update"
            ) and "not one per module" in _output(main, "update")
            assert _output(main, "empty") == "Updated project map entry: stats."
            assert (
                _output(main, "only")
                == _output(main, "named")
                == "Updated the project-wide traits."
            )
            assert "at least one of" in _output(main, "nothing")
            stored = project_map.read(main.project)
            assert stored.entries == (
                project_map.MapEntry(
                    "stats", ("stats.py",), "Computes the mean and the median.", "Sorts a copy."
                ),
            )
            assert stored.traits == "Tested with unittest."
            records = _records(main)
            assert (
                set(records) == {"map:stats", "map:traits"}
                and "Tested with unittest." in records["map:traits"].summary
            )

    asyncio.run(go())


def test_existing_file_wins_then_updates_one_entry_and_imports_hand_edit(tmp_path):
    async def go():
        async with _fusion(tmp_path, active=_ACTIVE) as (main, fake):
            original = project_map.ProjectMap(
                (
                    project_map.MapEntry("counts", ("stock",), "Counts rows.", "Totals rows."),
                    project_map.MapEntry("other", ("other.txt",)),
                ),
                "Portable layout.",
            )
            path = project_map.write(main.project, original)
            await _choose_turn(main, fake, 0)
            assert project_map.read(main.project) == original
            before = _records(main)
            assert set(before) == {"map:counts", "map:other", "map:traits"}
            # (a model fills every field: an empty traits beside a module's fields means "not given", not an error)
            await _turn(
                main,
                fake,
                _declare(),
                _update("counts", role="Counts boxes.", traits="", paths=[]),
                _update("counts", paths=["C:/outside.txt"], call_id="bad-path"),
                say("Updated."),
            )
            updated = project_map.read(main.project)
            assert (
                updated.entries[0].role == "Counts boxes."
                and updated.entries[1] == original.entries[1]
            )
            assert "project-relative" in _output(main, "bad-path") and str(
                main.project
            ) not in path.read_text(encoding="utf-8")
            stored = _records(main)
            assert (
                "Counts boxes." in stored["map:counts"].summary
                and stored["map:other"].id == before["map:other"].id
            )
            edited = project_map.ProjectMap(
                (project_map.MapEntry("counts", ("stock",), "Counts packages.", "Totals batches."),)
            )
            project_map.write(main.project, edited)
            await _turn(main, fake, call("read_project_map", {}, call_id="read_map"), say("Read."))
            assert "Counts packages." in _output(
                main, "read_map"
            ) and "Counts boxes." not in _output(main, "read_map")
            assert set(_records(main)) == {
                "map:counts",
                "map:other",
                "map:traits",
            }  # an explicit read does not sync writes
            assert project_map.read(main.project) == edited

    asyncio.run(go())


def test_two_writers_in_separate_profiles_serialize_the_portable_map(tmp_path, monkeypatch):
    from copy import copy
    from types import SimpleNamespace

    async def go():
        async with _fusion(tmp_path, active=_ACTIVE) as (main, fake):
            await _choose_turn(main, fake, 0)
            first = main._fusion
            second = copy(first)
            second.__dict__.pop("drive", None)
            second.parent = SimpleNamespace(
                project=main.project,
                manager=SimpleNamespace(
                    root=tmp_path / "second-profile" / "chatgpt", settings=main.manager.settings
                ),
            )
            assert second.drive.map_lock_target != first.drive.map_lock_target
            await asyncio.to_thread(second._edit_map, lambda current: current, selection="project")
            writing, attempted, finish = threading.Event(), threading.Event(), threading.Event()
            write, file_lock = project_map.write, project_map.portable_lock

            def hold(project, data):
                if not writing.is_set():
                    writing.set()
                    assert finish.wait(15)
                return write(project, data)

            def track(project):
                if writing.is_set():
                    attempted.set()
                return file_lock(project)

            monkeypatch.setattr(project_map, "write", hold)
            monkeypatch.setattr(project_map, "portable_lock", track)
            tasks = [
                asyncio.create_task(
                    first._map_delivery(("first.py",), "First job", "Writes the first result.")
                )
            ]
            try:
                await until(writing.is_set)
                tasks.append(
                    asyncio.create_task(
                        second._map_delivery(
                            ("second.py",), "Second job", "Writes the second result."
                        )
                    )
                )
                await until(attempted.is_set)
                assert not project_map.read(main.project).entries
            finally:
                finish.set()
                await asyncio.gather(*tasks)
            assert {entry.paths for entry in project_map.read(main.project).entries} == {
                ("first.py",),
                ("second.py",),
            }

    asyncio.run(go())
