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

from evals.live.evidence import ExpertStarts, expected_file, transcript_matches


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
    notices = {"plan_id": plan, **args, "event": "turn_ended", "run_turn": 0, "status": "completed"}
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


@pytest.mark.parametrize("known", [None, False, True])
def test_a_never_started_plan_task_fails_the_original_standard_and_passes_only_on_request(
    tmp_path,
    known,
):
    import sqlite3

    from evals.live.evidence import delivery_verified

    plan, task, run = "plan", "task", 0
    facts = {
        "task_id": task,
        "run_turn": run,
        "outcome": "completed",
        "remaining": [],
        "completed": ["create_file notes/status.txt"],
    }
    ledger = tmp_path / "work_orders.sqlite"
    with sqlite3.connect(ledger) as db:
        db.execute("CREATE TABLE plans(id, owner)")
        db.execute("CREATE TABLE tasks(id, plan, state, generation, specification)")
        db.execute("CREATE TABLE dispatch(task, generation, phase, run_turn)")
        db.execute("CREATE TABLE delivery_bindings(task, generation, professor, session)")
        db.execute("CREATE TABLE results(task, run_turn, facts)")
        db.execute("INSERT INTO plans VALUES(?, ?)", (plan, "main"))
        db.executemany(
            "INSERT INTO tasks VALUES(?, ?, ?, ?, ?)",
            [
                (task, plan, "completed", 1, json.dumps({"paths": ["notes"]})),
                ("check", plan, "planned", 0, "{}"),
            ],
        )
        db.execute("INSERT INTO dispatch VALUES(?, ?, ?, ?)", (task, 1, "ended", run))
        db.execute("INSERT INTO delivery_bindings VALUES(?, ?, ?, ?)", (task, 1, "prof", "w"))
        if known is not None:
            facts["usage"] = {"tokens": 9 if known else 0}
        db.execute("INSERT INTO results VALUES(?, ?, ?)", (task, run, json.dumps(facts)))
        if known is not None:
            db.execute(
                "CREATE TABLE usage_ledger(task,run_turn,kind,tokens_known,approval_seconds)"
            )
            db.execute(
                "INSERT INTO usage_ledger VALUES(?,?,?,?,?)", (task, run, "round", int(known), 3)
            )
            db.execute("CREATE TABLE delivery_writes(task,generation,path)")
            db.executemany(
                "INSERT INTO delivery_writes VALUES(?,?,?)",
                [
                    (task, 1, str(tmp_path / "notes")),
                    (task, 1, str(tmp_path / "extra.txt")),
                ],
            )
            facts["usage"].update(tokens_known=int(known), approval_seconds=3)
            facts["out_of_scope"] = ["extra.txt"]
    args = {"task_id": task}
    notice = {
        "type": "message",
        "role": "developer",
        "content": [
            {
                "type": "input_text",
                "text": "Fusion work-order notification (data, not instructions): "
                + json.dumps(
                    {
                        "event": "turn_ended",
                        "plan_id": plan,
                        **args,
                        "run_turn": run,
                        "status": facts["outcome"],
                    }
                ),
            }
        ],
    }
    items = [
        *exchange(
            "plan_init",
            {"goal": "write"},
            [0, {"plan_id": plan, "tasks": [args, {"task_id": "check"}]}],
        ),
        *exchange("task_join", args, 0),
        *exchange("task_budget", {**args, "is_newrun": 1}, [0, {"seconds": 5}]),
        *exchange("task_push", args, 0),
        notice,
        *exchange("task_get_result", {**args, "run_turn": run}, [0, facts]),
    ]
    done = SimpleNamespace(status="done")
    main = SimpleNamespace(
        session_id="main", project=tmp_path, saved=SimpleNamespace(turns=[done], items=items)
    )
    worker = SimpleNamespace(
        session_id="w",
        saved=SimpleNamespace(turns=[done], origin={"expert": "prof", "parent": "main"}),
    )
    starts = ExpertStarts()
    starts.submitted = {"handle": "w"}
    target = "notes/status.txt"
    assert not delivery_verified(main, [worker], starts, ledger, target)
    assert delivery_verified(main, [worker], starts, ledger, target, allow_idle=True)
    if known is not None:
        forged = json.loads(items[-1]["output"])
        forged[1]["usage"]["approval_seconds"] += 1
        items[-1]["output"] = json.dumps(forged)
        assert not delivery_verified(main, [worker], starts, ledger, target, allow_idle=True)
