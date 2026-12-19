# --------------------------------------------------------------------------
# Info      :   Keep work-order metadata outside version-0.4.0 formal result JSON.
# Author    :   WittyCode contributors
# Date      :   2026-12-11
# Guide     :   Use managed test-owned ledgers and synthetic native deliveries.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Metadata survives reopening without changing the legacy result document."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from contextlib import closing

import pytest

from core.fusion.task.types import Binding, Observation
from core.fusion.task.job_store import DomainError
from core.fusion.task.task_get_result import record_result
from tests.test_fusion_v12_contract import _Driver, _api, _formal, _queue


@pytest.mark.parametrize("known", [False, True])
def test_result_metadata_round_trip_preserves_legacy_json_and_repeat_estimates(tmp_path, known):
    async def run():
        project = tmp_path / "project"
        project.mkdir()

        class Writer(_Driver):
            async def start(self, delivery, task):
                binding = Binding("demo-expert", f"demo-{task['task_id']}")
                delivery.begin(binding, writes=(project / "scope",), root=project)
                self.starts.append(delivery.ticket)
                return binding

        driver = Writer()
        path = tmp_path / "ledger.sqlite"
        api = _api(path, driver)
        api.project = project
        code, plan = await api.plan_init(
            "Write a synthetic delivery",
            {"tasks": [{"id": "work", "goal": "Write fixtures", "paths": ["scope"]}]},
        )
        assert code == 0
        task = plan["tasks"][0]["task_id"]
        ticket = _queue(api, task)
        assert await api.task_push(task) == 0
        usage = {"tokens": 7 if known else 0, "steps": 2, "seconds": 3}
        facts = {
            **_formal("paused"),
            "usage": {**usage, "tokens_known": int(known), "approval_seconds": 4},
            "out_of_scope": ["extra/b.txt", "extra/a.txt"],
            "shell_changes": {
                "unattributed_out_of_scope": ["extra/other.txt"],
                "incomplete": not known,
            },
        }
        assert record_result(api, ticket, facts) == record_result(api, ticket, facts) == 0
        with api.store.transaction() as db:
            raw = db.execute("SELECT facts FROM results WHERE task=?", (task,)).fetchone()[0]
            assert json.loads(raw) == {
                "task_id": task,
                "run_turn": 0,
                **_formal("paused"),
                "usage": usage,
            }
            assert tuple(
                db.execute(
                    "SELECT tokens,tokens_known,approval_seconds FROM usage_ledger WHERE task=?",
                    (task,),
                ).fetchone()
            ) == (7 if known else None, int(known), 4)
        view = api.task_get_result(task, 0)[1]
        assert view["usage"] == facts["usage"]
        assert view["out_of_scope"] == ["extra/a.txt", "extra/b.txt"]
        assert view["shell_changes"] == facts["shell_changes"]
        for changed in (
            {**facts, "shell_changes": {**facts["shell_changes"], "incomplete": known}},
            {**facts, "usage": {**facts["usage"], "approval_seconds": 5}},
            {**facts, "usage": {**facts["usage"], "tokens_known": int(not known)}},
            {**facts, "out_of_scope": ["different.txt"]},
        ):
            with pytest.raises(DomainError) as caught:
                record_result(api, ticket, changed)
            assert caught.value.code == 409
        reopened = _api(path, driver)
        reopened.project = project
        assert reopened.task_get_result(task, 0) == [0, view]
        assert reopened.task_budget(task, 0, view)[0] == 0
        assert driver.usages[-1] == usage
        assert await reopened.resume(1, task) == 0
        assert len(driver.starts) == 2
        assert record_result(reopened, driver.starts[-1], _formal("completed")) == 1
        assert "out_of_scope" not in reopened.task_get_result(task, 1)[1]
        assert "shell_changes" not in reopened.task_get_result(task, 1)[1]
        with reopened.store.transaction() as db:
            assert (
                db.execute(
                    "SELECT facts FROM results WHERE task=? AND run_turn=0", (task,)
                ).fetchone()[0]
                == raw
            )

    asyncio.run(run())


def test_reconciled_native_result_settles_metadata_atomically_without_resending(tmp_path):
    async def run():
        path = tmp_path / "ledger.sqlite"
        driver = _Driver()
        api = _api(path, driver)
        api.project = tmp_path
        code, plan = await api.plan_init("Reconcile an ended delivery")
        assert code == 0
        task = plan["tasks"][0]["task_id"]
        ticket = _queue(api, task)
        driver.crash_after_send = True
        assert (await api.task_push(task))[0] == 1
        facts = {
            **_formal("paused"),
            "usage": {"tokens": 7, "tokens_known": 1, "approval_seconds": 3},
            "out_of_scope": ["extra.txt"],
            "shell_changes": {
                "unattributed_out_of_scope": [f"build/temporary-{i}.txt" for i in range(2000)],
                "incomplete": True,
            },
        }
        driver.observations[ticket] = Observation(
            "ended", Binding("demo-expert", f"demo-{task}"), facts
        )
        reopened = _api(path, driver, turn="continued")
        reopened.project = tmp_path
        assert await reopened.resume(0, plan["plan_id"]) == 0
        assert await reopened.resume(0, plan["plan_id"]) == 0
        assert driver.starts == [ticket]
        assert reopened.task_get_result(task, 0) == [0, {"task_id": task, "run_turn": 0, **facts}]
        with reopened.store.transaction() as db:
            assert tuple(
                db.execute(
                    "SELECT tokens,tokens_known,approval_seconds FROM usage_ledger WHERE task=?",
                    (task,),
                ).fetchone()
            ) == (7, 1, 3)
            raw = json.loads(
                db.execute("SELECT facts FROM results WHERE task=?", (task,)).fetchone()[0]
            )
            assert raw == {"task_id": task, "run_turn": 0, **_formal("paused")}

    asyncio.run(run())


@pytest.mark.parametrize("extended", [False, True])
def test_legacy_and_previous_extension_writers_preserve_original_documents(tmp_path, extended):
    async def run():
        path = tmp_path / "ledger.sqlite"
        driver = _Driver()
        api = _api(path, driver)
        _, plan = await api.plan_init("Read a legacy-written result")
        task = plan["tasks"][0]["task_id"]
        ticket = _queue(api, task)
        assert await api.task_push(task) == 0
        facts = _formal("paused")
        if extended:
            facts["usage"].update(tokens_known=0, approval_seconds=3)
            facts["out_of_scope"] = ["extra.txt"]
        expected = {"task_id": task, "run_turn": 0, **facts}
        raw = json.dumps(expected, ensure_ascii=False)
        with closing(sqlite3.connect(path)) as old:
            old.execute("INSERT INTO results(task,run_turn,facts) VALUES(?,?,?)", (task, 0, raw))
            old.execute("UPDATE tasks SET state='paused',estimate=NULL WHERE id=?", (task,))
            old.execute("UPDATE dispatch SET phase='ended' WHERE task=?", (task,))
            if extended:
                old.execute(
                    "INSERT INTO usage_ledger(task,run_turn,kind,tokens_known,approval_seconds) VALUES(?,0,'round',0,3)",
                    (task,),
                )
            old.commit()
        reopened = _api(path, driver)
        reopened.project = tmp_path
        assert reopened.task_get_result(task, 0) == [0, expected]
        assert reopened.task_budget(task, 0, expected)[0] == 0
        assert driver.usages[-1] == {"tokens": 7}
        assert record_result(reopened, ticket, facts) == 0
        with reopened.store.transaction() as db:
            assert len(
                db.execute("SELECT * FROM usage_ledger WHERE task=?", (task,)).fetchall()
            ) == int(extended)
            assert (
                db.execute("SELECT facts FROM results WHERE task=?", (task,)).fetchone()[0] == raw
            )

    asyncio.run(run())
