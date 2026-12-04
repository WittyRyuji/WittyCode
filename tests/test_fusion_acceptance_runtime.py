# --------------------------------------------------------------------------
# Info      :   Tests of fusion acceptance runtime.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-19
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from desktop.core.fusion.drive.retention import Retention
from desktop.core.transcript import NoticeBlock
from tests.fake_responses import call
from tests.test_fusion_identity_runtime import _brief, _fusion
from tests.test_fusion_route_runtime import ROUTE_GATES

GATES = (*ROUTE_GATES, "acceptance")
pytestmark = pytest.mark.fusion_gates("drive", "brief", "report", "route", "acceptance")


def _delegate(identity="Coder", *, call_id="delegate", **kwargs):
    return call("delegate_task", _brief(identity, **kwargs), call_id=call_id)


def _unit_delegate(*, call_id="unit", **overrides):
    task = {"task": "Count the stock.", "paths": [], "acceptance": "Count confirmed.", **overrides}
    return call("delegate_task", task, call_id=call_id)


def _verdict(main):
    drive = main._fusion.drive
    (verdict,) = [
        item.record
        for item in drive.candidates(shared=False, retention=Retention())
        if item.record.kind == "verdict"
    ]
    return json.loads("".join(drive.read(pointer) for pointer in verdict.pointers))


def _continuations(main):
    prefixes = (
        "Fusion verification is incomplete.",
        "Frozen unit checks are incomplete.",
        "The original user task is not complete.",
    )
    return [
        block["text"]
        for item in main.saved.items
        if item.get("role") == "developer" and isinstance(item.get("content"), list)
        for block in item["content"]
        if block.get("text", "").startswith(prefixes)
    ]


def _notices(main):
    return [
        block.text
        for turn in main.transcript.turns
        for block in turn.blocks
        if isinstance(block, NoticeBlock) and "本轮工作未验证" in block.text
    ]


def _l3_rename_route(verification, call_id, *, paths=("inventory.txt",), extra=()):
    return call(
        "submit_route",
        {
            "destination": "coder",
            "reason": "Mechanical rename.",
            "verification": verification,
            "items": [
                {
                    "id": "rename",
                    "workstream": "Inventory",
                    "role": "worker",
                    "score": 0.15,
                    "reason": "Mechanical.",
                    "paths": list(paths),
                },
                *extra,
            ],
        },
        call_id=call_id,
    )


def _declare_rename():
    return call(
        "declare_topic",
        {"kind": "simple", "intent": "execute", "topic": "Rename the inventory fields."},
    )


def _passed_runner_report():
    return call(
        "submit_report",
        {
            "status": "done",
            "summary": "Inventory checked.",
            "evidence": ["All inventory checks passed."],
            "notes": [],
            "ratings": [],
        },
    )


def _git(project, *arguments):
    executable = shutil.which("git")
    if executable is None:
        pytest.skip("git is unavailable")
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    subprocess.run(
        [
            executable,
            "-c",
            "core.hooksPath=" + os.devnull,
            "-c",
            "user.name=Demo",
            "-c",
            "user.email=demo@example.com",
            *arguments,
        ],
        cwd=project,
        env=env,
        check=True,
        capture_output=True,
    )


@pytest.mark.parametrize("git", [False, True])
def test_caches_left_by_a_test_run_are_not_out_of_scope_changes(tmp_path, git):
    # Found with a real model: in a git project a Coder's test run left __pycache__ behind, and a sampler was demanded for it.
    from desktop.core.fusion.runtime import WorkspaceStart

    (tmp_path / "stats.py").write_text("x = 1\n", encoding="utf-8")
    if git:
        _git(tmp_path, "init", "-q")
        _git(tmp_path, "add", "-A")
        _git(tmp_path, "commit", "-qm", "Fixture baseline")
    start = WorkspaceStart.capture(tmp_path)
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__" / "stats.cpython-311.pyc").write_bytes(b"compiled")
    (tmp_path / "stats.py").write_text("x = 2\n", encoding="utf-8")
    assert start is not None and start.changed(tmp_path) == {"stats.py"}
    if git:
        assert start.changed(tmp_path, for_exemption=True) == {"stats.py"}
