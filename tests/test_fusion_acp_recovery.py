# --------------------------------------------------------------------------
# Info      :   Only a native session proven never prompted may be recreated after CLI…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-17
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Only a native session proven never prompted may be recreated after CLI empty-session cleanup."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from core.fusion.native.guard import AcpRun
from core.session.record.saved import SavedTurn
from core.session.turn.record import ErrorBlock
from tests.app_support import ready_core
from tests.chatgpt_support import finish_turn
from tests.fakes import until
from tests.fusion_acp_support import make_guarded_engine

DEVIN = "devin:swe-2-high"
OLD_GUARD_ERROR = "Devin 未确认加载 Fusion 执行前保护；未发送模型请求。请更新兼容的 CLI。"


def requests(tmp_path):
    return [
        json.loads(line)
        for path in (tmp_path / "guarded").rglob("received.jsonl")
        for line in path.read_text(encoding="utf-8").splitlines()
    ]


async def start(core, tmp_path):
    await until(lambda: any(model["source"] == "devin" for model in core.catalog.models))
    core.settings.fusion_main = core.settings.fusion_light = DEVIN
    core.settings.fusion_workers = [DEVIN]
    cid = (await core.call("session.new", {"projectId": str(tmp_path / "proj"), "fusion": True}))[
        "id"
    ]
    return core.sessions[cid].controller


@pytest.mark.parametrize("attempted", [False, True], ids=["unknown-legacy", "already-attempted"])
def test_missing_native_context_is_never_recreated_when_a_request_might_have_run(
    tmp_path, attempted
):
    async def go():
        harness = make_guarded_engine(tmp_path)
        core, _, _, _, _ = await ready_core(tmp_path, devin_engine=harness.engine)
        try:
            main = await start(core, tmp_path)
            if attempted:
                assert main.send_prompt("One confirmed request")
                await finish_turn(main)
                assert main.saved.turns[-1].status == "done"
                await main.native_seat.acp.close()
            else:
                main.saved.origin["fusionAcp"] = {"session": "missing-native-context", "upto": 0}
            before = dict(main.saved.origin["fusionAcp"])
            harness.engine.cli.env["FAKE_FUSION_MISSING_SESSION"] = "1"
            assert main.send_prompt("Do not silently replay")
            await finish_turn(main)
            assert any(
                isinstance(block, ErrorBlock) and "未自动重放" in block.message
                for block in main.transcript.turns[-1].blocks
            )
            assert main.saved.origin["fusionAcp"] == before
            methods = [item["method"] for item in requests(tmp_path)]
            assert (
                methods.count("session/new") == int(attempted)
                and methods.count("session/load") == 1
            )
            assert methods.count("session/prompt") == int(attempted)
        finally:
            await core.shutdown()

    asyncio.run(go())


def test_legacy_recovery_requires_exact_local_guard_failures_and_zero_checkpoint():
    good = SimpleNamespace(model=DEVIN, status="failed", error=OLD_GUARD_ERROR)
    host = SimpleNamespace(saved=SimpleNamespace(turns=[good]), current_turn=None)
    run = AcpRun(host)
    assert run._never_prompted({"upto": 0})
    assert not run._never_prompted({"upto": 1, "promptAttempted": False})
    assert not run._never_prompted({"upto": 0, "promptAttempted": True})
    assert not run._never_prompted({"upto": 0, "promptAttempted": "false"})
    for model, status, error in [
        ("", "failed", OLD_GUARD_ERROR),
        (DEVIN, "done", ""),
        (DEVIN, "interrupted", ""),
        (DEVIN, "failed", "EngineRpcError: " + OLD_GUARD_ERROR),
        (DEVIN, "failed", "Other unknown failure"),
    ]:
        host.saved.turns = [good, SimpleNamespace(model=model, status=status, error=error)]
        assert not run._never_prompted({"upto": 0})
