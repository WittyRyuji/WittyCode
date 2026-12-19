# --------------------------------------------------------------------------
# Info      :   Check the lifecycle of external prompt hooks without opening a conversation.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Only the fake runner records calls; no hook process or model is started.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import asyncio

import pytest

from core.extension.local_sources import ConnectionError
from core.extension.session_hooks import SessionHooks


def test_start_context_survives_rejected_prompt_but_is_consumed_only_once(tmp_path):
    events = []

    class Runner:
        async def hooks(self, event, project, payload):
            assert project == tmp_path and payload["session_id"] == "demo"
            events.append(event)
            if event == "SessionStart":
                assert payload["source"] == "resume"
                return "startup context"
            if len(events) == 2:
                raise ConnectionError("connection.hook_denied")
            return "prompt context"

    async def run():
        state, runner = SessionHooks(), Runner()
        await state.end(runner, tmp_path, "demo")
        with pytest.raises(ConnectionError):
            await state.prompt(runner, tmp_path, "demo", "first", resumed=True)
        assert "startup context" in await state.prompt(
            runner, tmp_path, "demo", "retry", resumed=True
        )
        state.consumed()
        assert "startup context" not in await state.prompt(
            runner, tmp_path, "demo", "next", resumed=True
        )
        await state.end(runner, tmp_path, "demo")
        await state.end(runner, tmp_path, "demo")

    asyncio.run(run())
    assert events == [
        "SessionStart",
        "UserPromptSubmit",
        "UserPromptSubmit",
        "UserPromptSubmit",
        "SessionEnd",
    ]
