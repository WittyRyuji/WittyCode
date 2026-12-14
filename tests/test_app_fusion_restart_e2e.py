# --------------------------------------------------------------------------
# Info      :   Start a new desktop service and Electron for each side of a Fusion restart.
# Author    :   WittyCode contributors
# Date      :   2026-12-13
# Guide     :   Use the managed Windows suite with its local model and disposable profile.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.app_support import MODEL, OTHER_MODEL
from tests.electron_support import open_rig, run
from tests.fake_responses import call, say
from tests.fakes import until
from tests.test_app_fusion_e2e import select_fusion
from tests.test_fusion_debate_runtime import _declare
from tests.test_fusion_identity_runtime import _gates
from tests.test_fusion_v12_main_e2e import _receipt, _task

pytestmark = pytest.mark.ui

_FIRST = "Write the count and have it checked."
_SECOND = "What count did the reviewer confirm?"
_REPORT = "The count was checked."


def test_restart_with_l1_review_continues_once_without_redispatch(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    env = dict(os.environ, HOME=str(home), USERPROFILE=str(home))
    for phase in ("first", "resume"):
        subprocess.run(
            [sys.executable, "-B", "-m", __name__, str(tmp_path), phase],
            env=env,
            check=True,
            timeout=120,
        )


async def _first(rig):
    await select_fusion(rig)
    spec = {
        "tasks": [
            {
                "id": "count",
                "goal": "Write the count",
                "paths": ["count.txt"],
                "outputs": [{"artifact": "count.txt", "contract": "Number of parts"}],
                "inputs": [],
                "deps": [],
                "checks": ["qs"],
                "acceptance": "File contains 4",
            }
        ],
        "complexity_detail": {
            "files": [{"path": "count.txt"}],
            "relations": [],
            "acceptance": [{"object": "count", "condition": "File contains 4"}],
        },
    }
    writer = iter(
        [call("create_file", {"file_path": "count.txt", "content": "4"}), say("Wrote count.txt.")]
    )
    reviewer = iter(
        [
            call("read_file", {"file_path": "count.txt"}),
            say('{"status":"passed","result":"Confirmed 4"}'),
        ]
    )

    def answer(body):
        if body["model"] == OTHER_MODEL.split(":")[1]:
            return next(writer)
        outputs = {
            item["call_id"]: item["output"]
            for item in body["input"]
            if item.get("type") == "function_call_output"
        }
        if "plan" not in outputs:
            return next(reviewer)
        notices = [
            json.loads(value[value.index("{") :])
            for value in outputs.values()
            if value.startswith("Fusion work-order notification")
        ]
        for note in notices:
            ident = note["task_id"]
            if ident not in outputs:
                return call(
                    "task_get_result",
                    {"task_id": ident, "run_turn": note["run_turn"]},
                    call_id=ident,
                )
        return say(_REPORT if len(notices) == 2 else "Waiting for the review.")

    rig.plan.script(
        _declare(),
        call("plan_init", {"goal": _FIRST, "constraints": spec}, call_id="plan"),
        lambda body: call("task_join", {"task_id": _task(body)}, call_id="join"),
        lambda body: call(
            "task_budget", {"task_id": _task(body), "is_newrun": 1}, call_id="budget"
        ),
        lambda body: call("task_push", {"task_id": _task(body)}, call_id="push"),
        *([answer] * 9),
    )
    await rig.send(_FIRST)
    await until(lambda: bool(rig.plan.requests))
    main = rig.core.order[0].controller
    await until(lambda: not main.busy, timeout=35)
    last = rig.plan.requests[-1]
    assert _receipt(last, "push") == 0
    agents = main.active_team.registry.agents.values()
    assert {(e.seat, e.role, e.status, e.stage) for e in agents} == {
        ("L1", "main", "done", "work_order"),
        ("L2", "worker", "done", "work_order"),
    }
    check = next(e for e in agents if e.seat == "L1")
    code, review = _receipt(last, check.workstream)
    assert code == 0 and review["review"]["status"] == "passed", review
    await rig.wait_text(".transcript", _REPORT)
    assert (rig.project / "count.txt").read_text() == "4"
    return main


async def _phase(root, phase):
    from core.fusion.reference import aa_catalog, cognition_benchmark
    from desktop.setting.profile import AppSettings

    def offline(*args, **kwargs):
        raise OSError("Offline test")

    aa_catalog._urlopen = cognition_benchmark._urlopen = offline
    settings = AppSettings(
        default_model=MODEL,
        fusion_main=MODEL,
        fusion_workers=[OTHER_MODEL],
        fusion_light=OTHER_MODEL,
        fusion_preference=90,
        fusion_gates=_gates("v3"),
        think_chinese=False,
    )
    rig = await open_rig(root, settings=settings)
    receipt = root / "review.json"
    try:
        if phase == "first":
            main = await _first(rig)
            receipt.write_text(
                json.dumps([main.session_id, main.saved.fusion["agents"]]), encoding="utf-8"
            )
        else:
            session, agents = json.loads(receipt.read_text(encoding="utf-8"))
            row = f'.srow[data-session-id="cg:{session}"]'
            await rig.wait_for(row)
            await rig.click(row)
            await rig.wait_text(".transcript", _REPORT)
            assert not rig.plan.requests
            rig.plan.script(say("The reviewer confirmed 4."))
            await rig.send(_SECOND)
            await rig.wait_text(".transcript", "The reviewer confirmed 4.")
            main = rig.core.order[0].controller
            await until(lambda: not main.busy)
            assert session == main.session_id and [t.status for t in main.saved.turns] == [
                "done",
                "done",
            ]
            assert main.saved.fusion["agents"] == agents
            with main.active_team.orders.store.transaction() as db:
                dispatches = db.execute("SELECT task, phase, run_turn FROM dispatch").fetchall()
            assert sorted(map(tuple, dispatches)) == sorted(
                (e["workstream"], "ended", 0) for e in agents
            )
            assert not rig.plan.fake.title_requests
            [request] = rig.plan.requests
            assert request["model"] == MODEL.split(":")[1]
            messages = [i for i in request["input"] if i.get("role") == "user"]
            for text in (_FIRST, _SECOND):
                assert json.dumps(messages).count(text) == 1
            await rig.wait_for(".transcript .turnfoot.live", 0)
            await rig.js(
                "new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))))"
            )
            await rig.shot(
                ".transcript", Path(os.environ["WITTYCODE_TEST_EVIDENCE"]) / "l1-resume.png"
            )
    finally:
        await rig.finish()


if __name__ == "__main__":
    run(_phase(Path(sys.argv[1]), sys.argv[2]))
