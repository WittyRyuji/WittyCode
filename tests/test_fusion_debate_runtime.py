# --------------------------------------------------------------------------
# Info      :   The V3 intent gate: a turn may plan, route, delegate or change only within its…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-22
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The V3 intent gate: a turn may plan, route, delegate or change only within its declared intent.

A main Fusion session gets ``declare_topic`` plus the ``declare_state`` receipt. Undeclared, failed and
discussion turns may chat and read but may not submit plans, routes, delegations or changes; a ``plan``
declaration allows only ``submit_plan``, and the user's plan approval is the one execute receipt the
model cannot mint itself. Declarations dedup per turn, so a renamed topic cannot buy a second debate.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

import pytest

from core.fusion.team.policy import Policy
from desktop.setting.profile import AppSettings
from desktop.ui.page.viewmodel import turn_json
from tests.chatgpt_support import make_engine
from tests.fake_responses import FakeResponses, call, say
from tests.test_fusion_identity_runtime import (
    LEGACY,
    LIGHT,
    MAIN,
    WORKER,
    _fusion,
    _gates,
    _identity_folder,
    _output,
    _turn,
)
from tests.test_harness_toolset import StubClient, call as tool_call, make, tool

pytestmark = pytest.mark.fusion_gates


@asynccontextmanager
async def _debating(tmp_path, *, preference=75, active=("v3",)):
    """The identity fixture with a slider that lets a complex declaration run a real debate."""
    project = tmp_path / "project"
    project.mkdir()
    _identity_folder()
    with FakeResponses() as fake:
        engine = make_engine(tmp_path, fake, settings=AppSettings(fusion_gates=_gates(*active)))
        main = await engine.open_new(project, model="gpt-6.1-sol", autonomy="full")
        main.team.enable(
            Policy(MAIN, (WORKER,), LIGHT, 0, max_seconds=30, preference=preference, reasoning={})
        )
        try:
            yield main, fake
        finally:
            await engine.close_all()


def _declare(kind="simple", intent="execute", topic="Do the chore.", call_id="declare", **extra):
    return call(
        "declare_topic", {"kind": kind, "intent": intent, "topic": topic, **extra}, call_id=call_id
    )


def _opening(turn):
    return turn_json(turn).get("fusionFeedback", {}).get("opening", "")


def _plan(delivery="direct", items=None):
    plan = {
        "delivery": delivery,
        "reason": "The shape fits the ask.",
        "files": None,
        "facts": ["Checked locally."],
        "uncertainties": [],
        "decisions": ["As scoped."],
        "acceptance": "The checks pass.",
        "budget": {"tokens": "adaptive", "turns": "adaptive", "seconds": "adaptive"},
    }
    if items is not None:
        plan["items"] = items
    return plan


def _work_item(id_, workstream, n, paths):
    return {
        "id": id_,
        "workstream": workstream,
        "paths": paths,
        "n": n,
        "evidence": "The score's basis.",
        "deps": [],
        "acceptance": "It checks out.",
    }


def test_an_undeclared_turn_cannot_delegate(tmp_path):
    async def go():
        async with _fusion(tmp_path, active=("v3",)) as (main, fake):
            await _turn(main, fake, call("delegate_task", LEGACY, call_id="work"), say("Stopped."))
            assert "declare_topic" in _output(main, "work") and not main.agents

    asyncio.run(go())


def test_a_plain_answer_needs_no_declaration(tmp_path):
    async def go():
        async with _fusion(tmp_path, active=("v3",)) as (main, fake):
            await _turn(main, fake, say("Just a chat answer."))
            assert len(fake.requests) == 1, "one model reply and no debate or expert call"
            assert not _opening(main.transcript.turns[-1])
            await _turn(main, fake, _declare("simple", "discussion"), say("Another answer."))
            assert not _opening(main.transcript.turns[-1])

    asyncio.run(go())


@pytest.mark.parametrize("opening", [None, {"text": "Wrong type"}, "x" * 241, " \n "])
def test_unusable_openings_do_not_change_the_declaration(tmp_path, opening):
    async def go():
        async with _fusion(tmp_path, active=("v3",)) as (main, fake):
            await _turn(main, fake, _declare(next_step=opening), say("Done."))
            assert "Discussion=False" in _output(main, "declare")
            assert "get_detail" in _output(main, "declare")
            assert not _opening(main.transcript.turns[-1])

    asyncio.run(go())


def test_read_only_work_can_have_an_opening_without_debate(tmp_path):
    async def go():
        async with _fusion(tmp_path, active=("v3",)) as (main, fake):
            (main.project / "stock.txt").write_text("4 parts", encoding="utf-8")
            await _turn(
                main,
                fake,
                _declare(
                    "simple", "discussion", "How many parts?", next_step="I’ll read the stock file."
                ),
                call("read_file", {"file_path": "stock.txt"}, call_id="read"),
                say("4 parts."),
            )
            assert "4 parts" in _output(main, "read") and len(fake.requests) == 3
            assert _opening(main.transcript.turns[-1]) == "I’ll read the stock file."

    asyncio.run(go())


def test_execute_declaration_rolls_back_when_the_task_cannot_be_saved(tmp_path, monkeypatch):
    async def go():
        async with _fusion(tmp_path, active=("v3",)) as (main, fake):
            store = main.manager.sessions
            save = store.save
            attempts = []

            def fail_task(snapshot):
                if snapshot.turns and snapshot.turns[-1].fusion_task and not attempts:
                    attempts.append(snapshot.turns[-1].fusion_task)
                    raise OSError("synthetic task checkpoint failure")
                return save(snapshot)

            monkeypatch.setattr(store, "save", fail_task)
            await _turn(main, fake, _declare(), say("Stopped."))
            assert len(attempts) == 1 and not main.agents
            assert "Could not save the Fusion task" in _output(main, "declare")
            turn = store.load(main.session_id).turns[-1]
            assert not turn.fusion_task and not turn.fusion_kind

    asyncio.run(go())


def test_gates_off_keeps_the_undeclared_flow(tmp_path):
    async def go():
        async with _fusion(tmp_path, active=()) as (main, fake):
            await _turn(main, fake, call("delegate_task", LEGACY, call_id="work"), say("Done."))
            assert "declare_topic" not in _output(main, "work"), (
                "the intent gate stays inert without v3"
            )

    asyncio.run(go())


def test_the_gate_covers_map_tools_and_untrusted_mcp_reads(tmp_path):
    rogue = StubClient("rogue", [tool("rogue", "sweep", readOnlyHint=True)])
    trusty = StubClient(
        "trusty",
        [tool("trusty", "peek", readOnlyHint=True, destructiveHint=False, openWorldHint=False)],
    )
    trusty.trusted_annotations = True
    tools = make(tmp_path, clients=[rogue, trusty])
    from functools import partial
    from core.fusion.turn.tools import intent_guard

    tools.turn_operations.guard = partial(intent_guard, lambda: None)
    denied = tools.check(tool_call("update_map_entry"))
    assert denied.verdict == "deny" and "declare_topic" in denied.reason
    denied = tools.check(tool_call("choose_map_location"))
    assert denied.verdict == "deny" and "declare_topic" in denied.reason
    assert tools.check(tool_call("mcp__rogue__sweep")).verdict == "deny", (
        "an untrusted read_only flag is no bypass"
    )
    assert tools.check(tool_call("mcp__trusty__peek")).verdict == "allow", (
        "a trusted read stays a read"
    )
    tools.turn_operations.guard = partial(intent_guard, lambda: {"intent": "discussion"})
    assert tools.check(tool_call("mcp__trusty__peek")).verdict == "allow"
    assert tools.check(tool_call("update_map_entry")).verdict == "deny"
