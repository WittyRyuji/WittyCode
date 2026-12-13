# --------------------------------------------------------------------------
# Info      :   Running native Fusion prompts share steering and settlement through all three ACP profiles.
# Author    :   WittyCode contributors
# Date      :   2026-12-12
# Guide     :   Local scripted stdio peers and MCP only; no real model calls.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import asyncio
import json

import pytest

from core.session.state import SessionState
from core.prompt.context_envelope import strip
from tests.chatgpt_support import finish_turn
from tests.fakes import until
from tests.fusion_backend_support import configure, peers


@pytest.mark.parametrize("backend", ["devin", "factory", "antigravity"])
@pytest.mark.parametrize("role", ["main", "expert"])
@pytest.mark.parametrize("declared", [True, False])
def test_guarded_steer_joins_current_handle_rejects_without_loss_and_settles_all_replies(
    tmp_path, monkeypatch, backend, role, declared
):
    async def scenario():
        if not declared and backend == "factory":
            monkeypatch.setenv("FAKE_FACTORY_CAPABILITIES", '{"loadSession":true}')
        async with peers(
            tmp_path, monkeypatch, agy_steering=declared and backend == "antigravity"
        ) as (
            core,
            models,
            *_,
        ):
            if not declared and backend == "devin":
                monkeypatch.setitem(
                    core.devin.cli.env, "FAKE_DEVIN_CAPABILITIES", '{"loadSession":true}'
                )
            await configure(core, models, backend, backend, backend)
            project = tmp_path / "proj"
            cid = (await core.call("session.new", {"projectId": str(project), "fusion": True}))[
                "id"
            ]
            main = core.sessions[cid].controller
            if role == "expert":
                catalog = await asyncio.to_thread(main.manager.professors.open)
                identity = (await asyncio.to_thread(catalog.resolve, "Coder")).identity
                main = await main.manager.owned.worker(
                    main,
                    session_id="steering-expert",
                    expert="steering-expert",
                    requested_model=models[backend],
                    autonomy=main.autonomy,
                    fusion_identity=identity,
                )
            events = []
            emit = core.composer._emit

            def capture(kind, value):
                events.append((kind, value))
                emit(kind, value)

            monkeypatch.setattr(core.composer, "_emit", capture)
            assert main.send_prompt("[fusion-steer][lag] wait for follow-up")
            await until(lambda: main.native_seat.acp is not None and main.native_seat.acp.active)
            actor = main.native_seat.acp
            native, client, handle, turn = (
                actor.session,
                actor.client,
                main.execution,
                main.current_turn,
            )
            assert main.can_steer is declared, (
                actor.capabilities,
                actor.extensions,
                actor.client.running,
            )
            if not declared:
                assert actor.runner.prompt_turn.pending == 1 and main.execution is handle
                await main.interrupt()
                await until(lambda: not main.busy)
                assert main.send_prompt("next ordinary request")
                await finish_turn(main, timeout=30)
                assert main.saved.turns[-1].status == "done" and main.execution is not handle
                assert main.transcript.turns[-1].user_block.text == "next ordinary request"
                return
            assert (await main.steer("[fusion-refuse] rejected follow-up")).ok
            await until(lambda: not actor._steering_tasks)
            if role == "main":
                assert [
                    (value["id"], value["text"]) for kind, value in events if kind == "restore"
                ] == [(cid, "[fusion-refuse] rejected follow-up")]
            else:
                assert main.take_unadopted() == [("[fusion-refuse] rejected follow-up", ())]
            assert main.take_unadopted() == []
            assert not any(b.kind == "user" and b.steer for b in turn.blocks)
            assert "rejected follow-up" not in json.dumps(main.saved.items)
            assert (await main.steer("accepted running follow-up")).ok
            await until(lambda: actor.runner.prompt_turn.pending == 1)
            assert main.state is SessionState.RUNNING and main.execution is handle
            assert any(b.kind == "user" and b.pending for b in turn.blocks)
            await finish_turn(main, timeout=30)
            assert main.execution is handle and actor.client is client and actor.session == native
            assert len(main.transcript.turns) == 1 and main.saved.turns[-1].status == "done"
            steers = [b for b in turn.blocks if b.kind == "user" and b.steer]
            assert [(b.text, b.pending) for b in steers] == [("accepted running follow-up", False)]
            assert any(
                b.kind == "text" and "got: accepted running follow-up" in b.text
                for b in turn.blocks
            )
            assert json.dumps(main.saved.items).count("accepted running follow-up") == 2
            assert not main.steering.pending and not actor._steering_tasks
            assert (await main.steer("after the turn")).over
            assert actor.runner.prompt_turn.pending == 0
            stored = main.manager.sessions.load(main.session_id)
            assert stored.items == main.saved.items

    asyncio.run(scenario())


@pytest.mark.parametrize("backend", ["devin", "factory", "antigravity"])
def test_guarded_completed_prompt_routes_a_racing_steer_to_one_following_turn(
    tmp_path, monkeypatch, backend
):
    async def scenario():
        async with peers(tmp_path, monkeypatch, agy_steering=backend == "antigravity") as (
            core,
            models,
            *_,
        ):
            await configure(core, models, backend, backend, backend)
            cid = (
                await core.call(
                    "session.new", {"projectId": str(tmp_path / "proj"), "fusion": True}
                )
            )["id"]
            tab = core.sessions[cid]
            main = tab.controller
            settled, release = asyncio.Event(), asyncio.Event()
            durable = main.checkpoints.durable

            async def checkpoint(*args, **options):
                actor = main.native_seat.acp
                if (
                    not settled.is_set()
                    and actor is not None
                    and actor.runner is not None
                    and actor.runner.prompt_turn is not None
                    and actor.runner.prompt_turn.closed
                    and main.current_turn is not None
                ):
                    settled.set()
                    await release.wait()
                await durable(*args, **options)

            monkeypatch.setattr(main.checkpoints, "durable", checkpoint)
            assert (await core.call("session.send", {"id": cid, "text": "first complete prompt"}))[
                "ok"
            ]
            await until(settled.is_set, timeout=30)
            actor = main.native_seat.acp
            native, client = actor.session, actor.client
            requests = []
            run_prompt = actor.runner.run_prompt

            async def trace(saved, **content):
                requests.append(strip(content["sent"]))
                return await run_prompt(saved, **content)

            monkeypatch.setattr(actor.runner, "run_prompt", trace)
            assert await core.call(
                "session.send", {"id": cid, "text": "racing follow-up", "how": "steer"}
            ) == {"ok": True, "queued": True}
            assert len(tab.queue) == 1 and not actor._steering_tasks
            release.set()
            await until(lambda: len(main.saved.turns) == 2 and not main.busy, timeout=30)
            assert requests == ["racing follow-up"]
            assert actor.client is client and actor.session == native
            assert [turn.user_block.text for turn in main.transcript.turns] == [
                "first complete prompt",
                "racing follow-up",
            ]
            assert all(turn.status == "done" for turn in main.saved.turns)
            assert not tab.queue and not main.steering.pending

    asyncio.run(scenario())
