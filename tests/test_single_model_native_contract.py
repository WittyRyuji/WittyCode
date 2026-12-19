# --------------------------------------------------------------------------
# Info      :   Exercise each ordinary native desktop binding without a local model loop.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-06
# Guide     :   Use only the run-owned ACP and Factory peers; count user turns on their wires.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import json

import pytest

from core.harness.runtime import AgentLoop
from core.session.binding.identity import row_id
from core.session.state import SessionState
from core.session.turn.record import TurnStatus
from desktop.setting.catalog import ENGINE_PREFIXES, OWN_ENGINE
from desktop.ui.page.cache import Cache
from tests.app_support import ready_core
from tests.antigravity_support import make_engine as antigravity_engine, received
from tests.devin_support import make_engine, run
from tests.fakes import until
from tests.test_factory import engine_for, peer_requests


@pytest.mark.parametrize("backend", sorted(set(ENGINE_PREFIXES) - {OWN_ENGINE}))
def test_native_ordinary_turns_reopen_approve_and_cancel(tmp_path, monkeypatch, backend):
    def no_local_loop(*args, **kwargs):
        pytest.fail("A native session must not start a second tool loop")

    monkeypatch.setattr(AgentLoop, "__init__", no_local_loop)

    async def scenario():
        if backend == "devin":
            peer = make_engine(tmp_path)
            engines = {"devin_engine": peer.engine}
            model = "devin:swe-2-high"
            tool, allow, hold = "[approve]", "allow_once", "[slow]"

            def wire():
                # The isolated title side request may quote the first message; it is not a resend.
                return [
                    json.dumps(p)
                    for p in peer.requests("session/prompt")
                    if p["sessionId"] == native
                ]

        elif backend == "factory":
            engine, _, _ = engine_for(tmp_path)
            engines = {"factory_engine": engine}
            model = "factory:demo-model"
            tool, allow, hold = "[permission]", "proceed_once", "[hold]"

            def wire():
                return [
                    json.dumps(p["params"]["prompt"])
                    for p in peer_requests(tmp_path / "peer")
                    if p["method"] == "session/prompt" and p["params"]["sessionId"] == native
                ]
        elif backend == "antigravity":
            peer = antigravity_engine(tmp_path)
            engines = {"antigravity_engine": peer.engine}
            model = "antigravity:test-gemini"
            tool, allow, hold = "[approve]", "allow", "[hold]"

            def wire():
                return [
                    json.dumps(row["params"]["prompt"])
                    for row in received(peer)
                    if row.get("method") == "session/prompt"
                    and row["params"]["sessionId"] == native
                ]
        else:
            pytest.fail(f"Missing single-model peer for the registered native engine {backend}")

        core, *_ = await ready_core(
            tmp_path, plan=False, cache=Cache(tmp_path / "cache"), **engines
        )
        project = str(tmp_path / "proj")
        first, second, third = (
            "Inventory first turn",
            tool + " Inventory second turn",
            hold + " Inventory third turn",
        )

        def uses(tab):
            if backend in ("factory", "antigravity"):
                assert core.views.metadata(tab)["usageModels"] == {}
                return tab.controller.context.used or 0
            return sum(core.views.metadata(tab)["usageModels"].values())

        async def send(cid, text):
            assert (await core.call("session.send", {"id": cid, "text": text}))["ok"]
            return core.sessions[cid].controller

        try:
            await until(lambda: core.catalog.find(model))
            assert core.catalog.engine_of(model) == backend
            cid = (
                await core.call(
                    "session.new", {"projectId": project, "modelId": model, "fusion": False}
                )
            )["id"]
            original = await send(cid, first)
            await until(
                lambda: original.state is SessionState.READY and uses(core.sessions[cid]) > 0
            )
            previous = uses(core.sessions[cid])
            native = original.session_id
            await core.call("session.close", {"id": cid})
            await until(lambda: original.state is SessionState.CLOSED)
            cid = (
                await core.call(
                    "session.openSaved", {"projectId": project, "id": row_id(backend, native)}
                )
            )["id"]
            assert not core.engines.require(backend).controllers
            current = await send(cid, second)
            assert current is not original and current.session_id == native
            await until(lambda: current.transcript.pending_prompts())
            (prompt,) = current.transcript.pending_prompts()
            assert (
                await core.call(
                    "session.answerPermission", {"id": cid, "promptId": prompt.id, "value": allow}
                )
            )["ok"]
            await until(lambda: current.state is SessionState.READY)
            assert [t.status for t in current.transcript.turns] == [TurnStatus.DONE] * 2
            assert [t.user_block.text for t in current.transcript.turns] == [first, second]
            assert uses(core.sessions[cid]) > previous
            await send(cid, third)
            await until(lambda: any(third in p for p in wire()))
            await core.call("session.stop", {"id": cid})
            await until(lambda: current.state is SessionState.READY)
            assert current.transcript.turns[-1].status is TurnStatus.INTERRUPTED
            assert [sum(text in p for p in wire()) for text in (first, second, third)] == [1, 1, 1]
        finally:
            await core.shutdown()

    run(scenario())
