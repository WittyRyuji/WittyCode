# --------------------------------------------------------------------------
# Info      :   Verify the local controller directory admits only its own public history and workers.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Use synthetic checkpoints and no network or account configuration.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import asyncio

import pytest

from core.harness.errors import WittyHarnessError
from core.session.binding.owned import SessionScopeError
from core.session.record.saved import SavedSession, SavedTurn
from tests.chatgpt_support import make_engine


def test_scope_checked_before_repair_and_before_returning_a_live_owner(tmp_path, monkeypatch):
    from core.session.conversation import HarnessSession

    async def scenario():
        engine = make_engine(tmp_path, None, signed_in=False)
        store = engine.sessions
        project = tmp_path / "project"
        other = tmp_path / "other"
        saved = SavedSession("sample", str(project), turns=[SavedTurn(0, 1, status="running")])
        store.save(saved)
        path = store._path(saved.id)
        before = path.read_bytes()
        with pytest.raises(WittyHarnessError, match="harness.session.scope"):
            await engine.open_saved(other, saved.id)
        assert path.read_bytes() == before and not engine.controllers

        entered, release = asyncio.Event(), asyncio.Event()
        opens = 0
        real = HarnessSession.open_saved

        async def paused(ctl):
            nonlocal opens
            opens += 1
            entered.set()
            await release.wait()
            return await real(ctl)

        monkeypatch.setattr(HarnessSession, "open_saved", paused)
        first = asyncio.create_task(engine.open_saved(project, saved.id))
        await asyncio.wait_for(entered.wait(), 2)
        second = asyncio.create_task(engine.open_saved(project, saved.id))
        await asyncio.sleep(0)
        assert not second.done()
        release.set()
        a, b = await asyncio.gather(first, second)
        assert a is b and opens == 1
        try:
            with pytest.raises(WittyHarnessError, match="harness.session.scope"):
                await engine.open_saved(other, saved.id)
        finally:
            await engine.close_all()

    asyncio.run(scenario())


def test_private_worker_never_becomes_a_public_reopen_and_cannot_replace_an_existing_record(
    tmp_path,
):
    async def scenario():
        engine = make_engine(tmp_path, None, signed_in=False)
        project = tmp_path / "project"
        parent = await engine.owned.new(project)
        try:
            child = await engine.owned.worker(parent, session_id="sample", expert="worker")
            with pytest.raises(WittyHarnessError, match="harness.session.scope"):
                await engine.open_saved(project, child.session_id)
            assert not engine.sessions.contains(child.session_id), "preparation is not a dispatch"
            child.saved.turns.append(SavedTurn(0, 1, 2))
            child.saved.items.append({"type": "message", "role": "user", "content": "sample"})
            await child.close()
            path = engine.sessions._path(child.session_id)
            before = path.read_bytes()
            with pytest.raises(WittyHarnessError, match="harness.session.scope"):
                await engine.open_saved(project, child.session_id)
            with pytest.raises(SessionScopeError, match="session.scope.duplicate"):
                await engine.owned.worker(parent, session_id=child.session_id, expert="replacement")
            assert engine.controllers == [parent] and path.read_bytes() == before
        finally:
            await engine.close_all()

    asyncio.run(scenario())
