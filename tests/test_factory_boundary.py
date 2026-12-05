# --------------------------------------------------------------------------
# Info      :   Exercise the native Factory index and its process binding independently of a desktop.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Only a local synthetic peer runs. A browsing or rejected cross-project request starts nothing.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace


def test_factory_native_session_without_fusion_and_read_only_reopen_checks(tmp_path):
    subprocess.run(
        [sys.executable, "-IB", str(Path(__file__).resolve())], check=True, cwd=tmp_path, timeout=30
    )


async def exercise():
    class Isolate:
        def find_spec(self, fullname, path, target=None):
            if fullname.partition(".")[0] in {"desktop", "tests"} or fullname.startswith(
                ("core.fusion", "core.harness.runtime")
            ):
                raise AssertionError(fullname)

    sys.meta_path.insert(0, Isolate())
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root))
    from core.provider.factory import FactoryClient
    from core.provider.factory_engine import FactoryEngine
    from core.session.turn import TurnStatus

    work = Path.cwd()
    starts = []

    def peer(project, **handlers):
        starts.append(project)
        return FactoryClient(
            [sys.executable, str(root / "tests/fake_factory.py")],
            cwd=project,
            env={**os.environ, "FAKE_FACTORY_HOME": str(work / "peer")},
            **handlers,
        )

    engine = FactoryEngine(SimpleNamespace(), work / "index", client_factory=peer)
    project = work / "sample"
    project.mkdir()
    assert await engine.list_sessions(project) == [] and not starts
    assert "core.provider.factory_session" not in sys.modules
    try:
        session = await engine.open_new(project, model="demo-model")
        assert session.send_prompt("Inventory status")
        await session.execution.wait()
        assert session.transcript.turns[-1].status is TurnStatus.DONE
    finally:
        await engine.close_all()
    saved = FactoryEngine(SimpleNamespace(), work / "index", client_factory=peer)
    (row,) = await saved.list_sessions(project)
    assert row.id == session.session_id and row.title == session.title
    before = saved.index.path.read_bytes()
    try:
        await saved.open_saved(work / "other", row.id)
    except ValueError as error:
        assert "项目" in str(error)
    else:
        raise AssertionError("cross-project native binding accepted")
    assert len(starts) == 1 and not saved.controllers and saved.index.path.read_bytes() == before


def test_factory_link_checks_ownership_again_after_waiting_for_the_user():
    from core.provider.factory import FactoryLink

    async def exercise():
        current = True
        waiting = asyncio.Event()
        release = asyncio.Event()
        seen = []

        async def approve(*_):
            waiting.set()
            await release.wait()
            return {"selectedOption": "allow_once"}

        link = FactoryLink(
            current=lambda: current,
            notify=lambda *args: seen.append(args),
            request=approve,
            lost=seen.append,
        )
        pending = asyncio.create_task(link.request("droid.request_permission", {}, "one"))
        await waiting.wait()
        current = False
        release.set()
        assert await pending == {"selectedOption": "cancel"}
        link.notification("droid.session_notification", {})
        link.exit("old process")
        assert not seen

    asyncio.run(exercise())


if __name__ == "__main__":
    asyncio.run(exercise())
