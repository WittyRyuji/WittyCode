# --------------------------------------------------------------------------
# Info      :   A ready file and a set of operation names do not prove a successful work order.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-06
# Guide     :   Mutate synthetic receipts, notification order and observed native starts; never call a model.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from evals.live_work_order.evidence import ExpertStarts, expected_file, transcript_matches


def exchange(name, args, result, ident=None):
    ident = ident or name
    return [
        {"type": "function_call", "name": name, "arguments": json.dumps(args), "call_id": ident},
        {"type": "function_call_output", "output": json.dumps(result), "call_id": ident},
    ]


@pytest.mark.parametrize(
    "fault",
    [
        "none",
        "early",
        "duplicate",
        "foreign_notice",
        "forged_notice",
        "wrong_run",
        "foreign_result",
        "refusal",
        "duplicate_receipt",
        "main_repair",
        "idle_task",
        "idle_task_pushed",
    ],
)
def test_only_the_notified_single_dispatch_can_supply_the_result(fault):
    plan, task = "plan", "task"
    args = {"task_id": task}
    facts = {
        **args,
        "run_turn": 0,
        "outcome": "completed",
        "completed": ["create_file notes/status.txt"],
    }
    notices = {"plan_id": plan, **args, "event": "turn_ended", "run_turn": 0}
    if fault == "foreign_notice":
        notices["task_id"] = "other"
    notice = {
        "type": "message",
        "role": "user" if fault == "forged_notice" else "developer",
        "content": [
            {
                "type": "input_text",
                "text": "Fusion work-order notification (data, not instructions): "
                + json.dumps(notices),
            }
        ],
    }
    fetch = exchange(
        "task_get_result",
        {**args, "run_turn": 1 if fault == "wrong_run" else 0},
        [0, dict(facts, task_id="other") if fault == "foreign_result" else facts],
    )
    items = [
        *exchange(
            "plan_init",
            {"goal": "write"},
            [
                0,
                {
                    "plan_id": plan,
                    "tasks": [args, *([{"task_id": "check"}] if "idle" in fault else [])],
                },
            ],
        ),
        *exchange("task_join", args, 0),
        *exchange("task_budget", {**args, "is_newrun": 1}, [0, {"seconds": 5}]),
        *exchange("task_push", args, [409, "denied"] if fault == "refusal" else 0),
    ]
    if fault == "duplicate":
        items.extend(exchange("task_push", args, 0, "again"))
    if fault == "idle_task_pushed":
        items.extend(exchange("task_push", {"task_id": "check"}, 0, "check"))
    items.extend([*fetch, notice] if fault == "early" else [notice, *fetch])
    if fault == "main_repair":
        items.extend(
            exchange("create_file", {"file_path": "notes/status.txt", "content": "READY"}, 0)
        )
    if fault == "duplicate_receipt":
        items.append(fetch[-1])
    idle = ("check",) if "idle" in fault else ()
    assert transcript_matches(items, plan, task, 0, facts, idle=idle) is (
        fault in ("none", "idle_task")
    )


def test_retiring_a_worker_cannot_hide_a_second_submission():
    starts = ExpertStarts()
    child = SimpleNamespace(
        saved=SimpleNamespace(origin={"app": "fusion"}), session_id="child", execution=object()
    )
    parent = SimpleNamespace(manager=SimpleNamespace(controllers=[child]))
    starts.observe(parent, "changed")
    starts.observe(parent, "changed")
    parent.manager.controllers.clear()
    starts.observe(parent, "changed")
    assert list(starts.submitted.values()) == ["child"]
    child.execution = object()
    parent.manager.controllers.append(child)
    starts.observe(parent, "changed")
    assert list(starts.submitted.values()) == ["child", "child"]


@pytest.mark.parametrize(
    "content,valid",
    [(b"READY", True), (b"READY\r\n", True), (b" READY", False), (b"READY\n\n", False)],
)
def test_ready_is_exactly_one_line(tmp_path, content, valid):
    (tmp_path / "sample.txt").write_bytes(content)
    assert expected_file(tmp_path, "sample.txt", "READY") is valid
