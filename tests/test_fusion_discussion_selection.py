# --------------------------------------------------------------------------
# Info      :   The preliminary discussion uses the configured, available L2 pool, not the first slot.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-09
# Guide     :   Run with the managed test runner.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The preliminary discussion uses the configured, available L2 pool, not the first slot."""

import asyncio
from dataclasses import replace
from types import SimpleNamespace

import pytest

from core.fusion.discussion import debate_bridge
from core.fusion.reference import profiles
from core.fusion.errors import WittyFusionError
from tests.test_fusion_debate_ledger import _controller, _script, _verdict


@pytest.mark.parametrize(
    "scores,available,winner,note",
    [
        ([99, 41, 55], [1, 1, 1], 2, ""),
        ([99, 55, 55], [1, 1, 1], 1, ""),
        ([99, 41, 55], [1, 1, 0], 1, ""),
        ([99, None, None], [1, 1, 1], 1, "unknown"),
        ([99, 41, 55], [1, 0, 0], 0, "same-family"),
        ([99, 41, 55], [0, 0, 0], None, None),
    ],
)
def test_actual_tool_free_requests_follow_selection(
    tmp_path, monkeypatch, scores, available, winner, note
):
    main = _controller(tmp_path, preference=30)
    pool = ("chatgpt:gpt-low", "api:demo:claude-low", "api:demo:gemini-high")
    registry = main.active_team.registry
    registry.policy = replace(registry.policy, workers=pool)
    main.manager.model_info = (
        lambda model: model
        not in {
            page.removeprefix("chatgpt:") for page, enabled in zip(pool, available) if not enabled
        }
        or None
    )
    rows = [{"level": "L2", "model_id": p, "aa_index": score} for p, score in zip(pool, scores)]
    monkeypatch.setattr(profiles, "candidates", lambda root, policy: rows)
    calls = _script(
        main, "What if the file changed?", _verdict(hypothesis="The file may have changed.")
    )
    if winner is None:
        with pytest.raises(WittyFusionError) as refusal:
            asyncio.run(debate_bridge.discuss(main, "Inspect the configuration."))
        assert refusal.value.reason == "fusion.discussion.workers"
        assert not calls
        return
    result = asyncio.run(debate_bridge.discuss(main, "Inspect the configuration."))
    assert [req["model"] for req in calls] == [pool[winner].removeprefix("chatgpt:"), "gpt-6.1-sol"]
    assert all(not req.get("tools") for req in calls)
    assert result.hypothesis and note in result.note


@pytest.mark.parametrize("setting", [False, True])
def test_user_discussion_flag_overrides_main_without_changing_intent(setting):
    turn = SimpleNamespace(
        user_block=SimpleNamespace(text=f"Discussion={setting}; inspect the settings.")
    )
    choice, reason = debate_bridge.discussion_choice(turn, None, not setting, "Try the opposite.")
    assert choice is setting and "explicitly" in reason
