# --------------------------------------------------------------------------
# Info      :   The neutral handle lifecycle shared by the own loop and the native ACP adapter.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-06
# Guide     :   Synthetic hosts only; the engines' own regressions cover how they use it.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The neutral handle lifecycle shared by the own loop and the native ACP adapter."""

from __future__ import annotations

import asyncio
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.session.lifecycle import HandleLifecycle
from core.session.state import SessionState
from core.session.view.transcript import Transcript


def host(state=SessionState.READY):
    seen = []
    found = SimpleNamespace(
        state=state,
        last_error="",
        transcript=Transcript(),
        close_requested=False,
        seen=seen,
    )
    found.notify = lambda kind: seen.append(("notify", kind, found.state))
    found.changed = lambda: seen.append(("changed",))
    return found


def test_close_runs_once_for_every_caller_and_orders_the_release_steps():
    async def go():
        session = host()
        life = HandleLifecycle(session)
        runs = []

        async def run():
            runs.append("run")
            await asyncio.sleep(0.01)
            life.closed(
                before=lambda: session.seen.append(("before", session.state)),
                release=lambda: session.seen.append(("release", session.state)),
                after=lambda: session.seen.append(("after", session.state)),
            )

        await asyncio.gather(
            life.close(run, first=lambda: runs.append("first")),
            life.close(run, first=lambda: runs.append("first")),
        )
        assert runs == ["first", "run"] and session.close_requested
        assert session.seen == [
            ("before", SessionState.READY),
            ("release", SessionState.CLOSED),
            ("notify", "state", SessionState.CLOSED),
            ("after", SessionState.CLOSED),
        ]

    asyncio.run(go())


def test_a_lost_connection_fails_the_running_turn_or_notes_it_and_offers_reconnecting():
    session = host(SessionState.RUNNING)
    turn = session.transcript.start_turn("hi")
    ended = []
    HandleLifecycle(session).lost("process exited", turn, end_turn=ended.append)
    assert session.state is SessionState.DEAD and ended == [turn]
    assert any(b.kind == "error" and b.recoverable for b in turn.blocks)
    idle = host()
    HandleLifecycle(idle).lost("process exited", None, end_turn=ended.append)
    assert idle.state is SessionState.DEAD and idle.last_error == "process exited"


@pytest.mark.parametrize("outcome", ["restored", "failed", "cancelled", "closing"])
def test_reconnect_restores_once_and_a_failure_stays_dead_with_a_way_back(outcome):
    async def go():
        session = host(SessionState.DEAD)
        from desktop.ui.service.errors import session_message

        life = HandleLifecycle(session, present=session_message)

        async def restore():
            if outcome == "failed":
                raise OSError("no binary")
            if outcome == "cancelled":
                raise asyncio.CancelledError
            if outcome == "closing":
                session.close_requested = True

        if outcome == "cancelled":
            with pytest.raises(asyncio.CancelledError):
                await life.reconnect(restore, describe=lambda e: f"desc {e}")
        else:
            await life.reconnect(restore, describe=lambda e: f"desc {e}")
        expected = {
            "restored": SessionState.READY,
            "failed": SessionState.DEAD,
            "cancelled": SessionState.DEAD,
            "closing": SessionState.OPENING,
        }[outcome]
        assert session.state is expected
        if outcome == "failed":
            assert session.last_error == "重新连接失败：desc no binary"

    asyncio.run(go())


def test_reconnect_without_a_process_only_brings_a_dead_handle_back():
    async def go():
        dead, ready = host(SessionState.DEAD), host(SessionState.READY)
        await HandleLifecycle(dead).reconnect()
        await HandleLifecycle(ready).reconnect()
        assert dead.state is SessionState.READY and ready.seen == []

    asyncio.run(go())


def test_the_lifecycle_module_imports_no_engine_fusion_or_desktop_code():
    root = Path(__file__).resolve().parents[1]
    probe = (
        "import sys; sys.path.insert(0, sys.argv[1]); import core.session.lifecycle; "
        "bad = [m for m in sys.modules if m.split('.')[0] in ('desktop', 'tests') "
        "or m.startswith(('core.fusion', 'core.harness', 'core.provider'))]; "
        "assert not bad, bad"
    )
    subprocess.run([sys.executable, "-IB", "-c", probe, str(root)], check=True, timeout=30)
