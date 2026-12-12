# --------------------------------------------------------------------------
# Info      :   Exercise persistence pairs through their actual writers and readers.
# Author    :   WittyCode contributors
# Date      :   2026-12-10
# Guide     :   Synthetic records contain no user history and make no model calls.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Writer-generated policy and expert records must survive archive hydration."""

from __future__ import annotations

import asyncio
import json
import logging
import subprocess
import sys
from dataclasses import replace
from types import SimpleNamespace

import pytest

from core.error.log import ErrorLog, ErrorLogHandler
from core.fusion.errors import WittyFusionRestoreError
from desktop.localization.messages import message
from tests.app_support import MODEL, OTHER_MODEL, ready_core, save_conversation
from core.fusion.team.agent_team import TeamSettings
from core.fusion.team.policy import Policy
from core.fusion.team.registry import FusionRegistry


@pytest.mark.parametrize(
    "seat,role,model",
    [
        ("L1", "main", "chatgpt:main"),
        ("L2", "worker", "chatgpt:worker"),
        ("L3", "light", "chatgpt:light"),
    ],
)
@pytest.mark.parametrize("status", ["idle", "running", "done", "failed", "interrupted"])
def test_work_order_expert_writer_reader_symmetry(tmp_path, seat, role, model, status):
    """Use the production assignment and completion path for every writable work-order seat."""

    registry = FusionRegistry(
        tmp_path, Policy("chatgpt:main", ("chatgpt:worker",), "chatgpt:light", 0)
    )
    expert = registry.assign_workstream(
        "Synthetic check", (), model, role, seat=seat, stage="work_order"
    )
    if status != "idle":
        registry.begin(expert.id)
    if status not in ("idle", "running"):
        registry.finish(expert.id, status=status, tokens=17)
    raw = registry.to_json()
    restored = FusionRegistry.from_json(tmp_path, json.loads(json.dumps(raw)))
    if status == "running":
        assert restored.agents[expert.id].status == "interrupted"
        assert restored.unmetered and restored.had_unknown
    else:
        assert restored.to_json() == raw
    assert restored.agents[expert.id].role == role


def test_retired_l1_check_survives_main_model_change(tmp_path):
    """Generate retirement through the actual policy-edit writer, not a hand-edited archive."""

    registry = FusionRegistry(
        tmp_path, Policy("chatgpt:main", ("chatgpt:worker",), "chatgpt:light", 0)
    )
    expert = registry.assign_workstream(
        "Historical check", (), "chatgpt:main", "main", seat="L1", stage="work_order"
    )
    registry.begin(expert.id)
    registry.finish(expert.id, status="done", tokens=0)
    prepared = TeamSettings(SimpleNamespace(registry=registry)).prepare_policy(
        replace(registry.policy, main="chatgpt:next")
    )
    assert prepared.agents[expert.id].status == "retired"
    raw = prepared.to_json()
    assert FusionRegistry.from_json(tmp_path, json.loads(json.dumps(raw))).to_json() == raw


def test_l1_check_archive_opens_in_a_fresh_process_without_writing(tmp_path):
    """Reopen a writer-generated session with a Main-model check, preserving its exact bytes."""

    from core.session.record.saved import SavedSession
    from core.session.record.store import SessionStore

    registry = FusionRegistry(
        tmp_path, Policy("chatgpt:main", ("chatgpt:worker",), "chatgpt:light", 0)
    )
    registry.assign_workstream(
        "Synthetic check", (), "chatgpt:main", "main", seat="L1", stage="work_order"
    )
    store = SessionStore(tmp_path)
    ident = "a" * 32
    store.save(
        SavedSession(id=ident, project=str(tmp_path), model="main", fusion=registry.to_json())
    )
    archive = tmp_path / "sessions" / f"{ident}.json"
    before, stamp = archive.read_bytes(), archive.stat().st_mtime_ns
    code = """
import json, sys
from pathlib import Path
from core.fusion.team.registry import FusionRegistry
from core.session.record.store import SessionStore
root = Path(sys.argv[1])
saved = SessionStore(root).load(sys.argv[2])
restored = FusionRegistry.from_json(root, saved.fusion)
print(json.dumps([(agent.role, agent.seat) for agent in restored.agents.values()]))
"""
    result = subprocess.run(
        [sys.executable, "-B", "-c", code, str(tmp_path), ident],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    assert json.loads(result.stdout) == [["main", "L1"]]
    assert archive.read_bytes() == before and archive.stat().st_mtime_ns == stamp


def test_policy_writer_reader_symmetry():
    """Cover scalar legacy and explicit multi-model pools through the public codec."""

    policy = Policy(
        "chatgpt:main",
        ("chatgpt:worker", "api:demo:worker"),
        "chatgpt:light",
        0,
        lights=("chatgpt:light", "devin:small"),
    )
    assert Policy.from_json(json.loads(json.dumps(policy.to_json()))) == policy


@pytest.mark.parametrize(
    "field,reason",
    [
        ("calls", "budget"),
        ("policy", "policy"),
        ("unitPlans", "ledger"),
        ("agents", "expert_record"),
        ("enabled", "mode"),
        ("model", "main_model"),
        ("owner", "owner"),
    ],
)
def test_restore_reports_the_failed_stage_without_rewriting_the_archive(tmp_path, field, reason):
    async def scenario():
        core, fake, _, _, engine = await ready_core(tmp_path)
        sink = ErrorLog(tmp_path / "isolated-profile")
        handler = ErrorLogHandler(sink)
        logger = logging.getLogger()
        logger.addHandler(handler)
        try:
            project = (tmp_path / "proj").resolve()
            ident = "a" * 32
            save_conversation(engine, project, ident, "Synthetic history")
            saved = engine.sessions.load(ident)
            registry = FusionRegistry(project, Policy(MODEL, (OTHER_MODEL,), OTHER_MODEL, 0))
            registry.assign_workstream(
                "Synthetic check", (), MODEL, "main", seat="L1", stage="work_order"
            )
            saved.fusion = registry.to_json()
            if field == "calls":
                saved.fusion["calls"] = -1
            elif field == "policy":
                saved.fusion["policy"]["main"] = "invalid:model"
            elif field == "unitPlans":
                saved.fusion["unitPlans"] = []
            elif field == "agents":
                saved.fusion["agents"][0]["role"] = "broken"
            elif field == "enabled":
                saved.fusion["enabled"] = "broken"
            elif field == "model":
                saved.model = "gpt-6-luna"
            elif field == "owner":
                saved.origin["fusionOwner"] = ""
            engine.sessions.save(saved)
            path = engine.root / "sessions" / f"{ident}.json"
            original, stamp = path.read_bytes(), path.stat().st_mtime_ns
            before = len(fake.requests)
            with pytest.raises(WittyFusionRestoreError) as caught:
                await engine.open_saved(project, ident)
            assert caught.value.reason == "fusion.restore." + reason
            assert caught.value.code == (409 if reason in ("mode", "main_model") else 422)
            assert path.read_bytes() == original and path.stat().st_mtime_ns == stamp
            assert len(fake.requests) == before
            records = [
                json.loads(line)
                for p in sink.folder.glob("error.*.log")
                for line in p.read_text(encoding="utf-8").splitlines()
            ]
            record = next(row for row in records if row["reason"] == caught.value.reason)
            assert record["session_id"] == ident and record["stage"] == "fusion.restore"
            shown = caught.value.to_payload(message)
            assert shown["ErrorCode"] == caught.value.code and shown["ErrorMsg"]
            assert "invalid:model" not in json.dumps(shown)
        finally:
            logger.removeHandler(handler)
            handler.close()
            await core.shutdown()
        assert path.read_bytes() == original and path.stat().st_mtime_ns == stamp

    asyncio.run(scenario())
