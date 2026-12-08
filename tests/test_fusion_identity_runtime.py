# --------------------------------------------------------------------------
# Info      :   Tests of fusion identity runtime.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-19
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

import pytest

from core.fusion.gates import GATES
from core.fusion.policy import Policy
from desktop.setting.profile import AppSettings, default_settings_path
from tests.chatgpt_support import finish_turn, make_engine
from tests.fake_responses import FakeResponses

pytestmark = pytest.mark.fusion_gates

MAIN = "chatgpt:gpt-6.1-sol"
WORKER = "chatgpt:gpt-6.1-sol"
LIGHT = "chatgpt:gpt-6-luna"
DEVIN = "devin:swe-2-high"
LEGACY = {
    "workstream": "Inventory",
    "paths": ["inventory.txt"],
    "model": WORKER,
    "role": "worker",
    "task": "Check stock.",
}


def _brief(identity="Coder", **overrides):
    return {
        "identity": identity,
        "workstream": "Inventory",
        "goal": "Verify stock totals.",
        "constraints": "Stay in the project.",
        "acceptance": "Counts match the inventory.",
        "paths": ["inventory.txt"] if identity == "Coder" else [],
        "budget": {"steps": 8},
        **overrides,
    }


def _gates(*active):
    return {name: name in active for name in GATES}


def _identity_folder():
    folder = default_settings_path().parent / "configs" / "agents"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


@asynccontextmanager
async def _fusion(tmp_path, *, active=("brief",), max_seconds=30):
    project = tmp_path / "project"
    project.mkdir()
    _identity_folder()
    with FakeResponses() as fake:
        engine = make_engine(tmp_path, fake, settings=AppSettings(fusion_gates=_gates(*active)))
        main = await engine.open_new(project, model="gpt-6.1-sol", autonomy="full")
        main.team.enable(
            Policy(
                MAIN,
                (WORKER,),
                LIGHT,
                0,
                max_seconds=max_seconds,
                preference=25,
                reasoning={f"worker:{WORKER}": "medium"},
            )
        )
        try:
            yield main, fake
        finally:
            await engine.close_all()


async def _turn(main, fake, *responses):
    fake.script(*responses)
    assert main.send_prompt("Check the inventory.")
    await finish_turn(main)


def _output(controller, call_id):
    return next(
        item["output"]
        for item in controller.saved.items
        if item.get("type") == "function_call_output" and item.get("call_id") == call_id
    )


def _names(tools):
    return {item["name"] for item in tools}


def _manual_steps(main, low=1, high=1):
    """Only a both-manual band can give an expert a tiny real step limit; adaptive sizing floors at 16."""
    settings = main.manager.settings
    settings.fusion_steps_min, settings.fusion_steps_min_adaptive = low, False
    settings.fusion_steps_max, settings.fusion_steps_max_adaptive = high, False


def test_current_profile_refreshes_text_but_preserves_legacy_limits(tmp_path):
    from core.fusion.expert_catalog import ExpertCatalog

    (_identity_folder() / "Coder.md").write_text(
        "---\nname: Coder\ntools: read\n---\nLegacy prompt.", encoding="utf-8"
    )

    async def go():
        async with _fusion(tmp_path) as (main, _):
            catalog = ExpertCatalog(default_settings_path().parent / "fusion-experts")
            assert (
                await main.active_team.experts.current_profile("Coder")
            ).instructions == "Legacy prompt."
            for version in (1, 2):
                text = f"Check inventory using protocol {version}."
                catalog.update("Coder", name=f"Implementer {version}", markdown="---\n---\n" + text)
                profile = await main.active_team.experts.current_profile("Coder")
                assert (profile.name, profile.display_name, profile.tools) == (
                    "Coder",
                    f"Implementer {version}",
                    {"read"},
                )
                assert (
                    profile.instructions == text + "\nDo not delegate or write to long-term memory."
                )

    asyncio.run(go())
