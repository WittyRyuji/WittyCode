# --------------------------------------------------------------------------
# Info      :   Verify additive SQLite migrations using real JobStore writes and reopenings.
# Author    :   WittyCode contributors
# Date      :   2026-12-10
# Guide     :   All databases and rollback probes are owned by this managed test run.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Schema upgrades preserve old ledger rows and roll back the whole migration."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from core.fusion.task import job_schema
from core.fusion.task.job_store import DomainError, JobStore
from core.fusion.task.task_get_result import record_result
from tests.test_fusion_v12_contract import _Driver, _api, _formal, _get_plan, _plan, _queue


LEGACY_TABLES = (
    "plans",
    "members",
    "tasks",
    "order_seats",
    "order_choices",
    "check_seats",
    "dispatch",
    "delivery_bindings",
    "delivery_writes",
    "results",
    "contract_receipts",
)


def test_empty_store_and_legacy_store_open_at_the_latest_version(tmp_path):
    """A version-zero database with real work-order rows upgrades without rewriting them."""

    path = tmp_path / "old.sqlite"
    with closing(sqlite3.connect(path)) as db:
        db.executescript(
            (Path(__file__).parent / "fixtures" / "job-store-v040.sql").read_text(encoding="utf-8")
        )
        db.execute(
            "INSERT INTO plans VALUES (?,?,?,?,?,?,?,?)",
            ("p", "o", "u", "goal", "{}", "active", None, 0),
        )
        db.execute(
            "INSERT INTO tasks VALUES (?,?,?,?,?,?,?,?,?)",
            ("t", "p", "task", "{}", "draft", 0, None, None, None),
        )
        db.execute("INSERT INTO members VALUES (?,?)", ("p", "t"))
        db.commit()
        before = {t: db.execute(f"SELECT * FROM {t}").fetchall() for t in LEGACY_TABLES}
    store = JobStore(path)
    with store.transaction() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == job_schema.VERSION
        assert {
            t: [tuple(row) for row in db.execute(f"SELECT * FROM {t}")] for t in LEGACY_TABLES
        } == before
    empty = JobStore(tmp_path / "new.sqlite")
    with empty.transaction() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == job_schema.VERSION
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert tables == {
            *LEGACY_TABLES,
            "delivery_baseline",
            "usage_ledger",
            "user_limits",
            "handoffs",
            "observations",
            "watch_reports",
            "task_identity",
            "shell_changes",
        }


def test_v2_upgrade_preserves_all_rows_and_attaches_v3_evidence(tmp_path, monkeypatch):
    path = tmp_path / "v2.sqlite"
    with closing(sqlite3.connect(path)) as db:
        db.executescript(
            (Path(__file__).parent / "fixtures" / "job-store-v040.sql").read_text(encoding="utf-8")
        )
        db.executescript("""
            INSERT INTO plans VALUES ('p','owner','turn','goal','{}','active',NULL,0);
            INSERT INTO tasks VALUES ('t','p','task','{}','paused',1,NULL,'expert','session');
            INSERT INTO members VALUES ('p','t');
            INSERT INTO order_seats VALUES ('t','L2','worker',NULL);
            INSERT INTO order_choices VALUES ('t','assigned');
            INSERT INTO check_seats VALUES ('t','L1','reviewer',NULL,'check');
            INSERT INTO dispatch VALUES ('t',1,'ended',0);
            INSERT INTO delivery_bindings VALUES ('t',1,'expert','session');
            INSERT INTO delivery_writes VALUES ('t',1,'output');
            INSERT INTO results VALUES ('t',0,'{"outcome":"paused","reason":"budget.steps"}');
            INSERT INTO contract_receipts VALUES ('t',0,'1','[]');
        """)
        original = {name: db.execute(f"SELECT * FROM {name}").fetchone() for name in LEGACY_TABLES}
    with monkeypatch.context() as patch:
        patch.setattr(job_schema, "VERSION", 2)
        with JobStore(path).transaction(write=True) as db:
            assert db.execute("PRAGMA user_version").fetchone()[0] == 2
            db.execute("INSERT INTO delivery_baseline VALUES ('t',1,'output',NULL)")
            db.execute("INSERT INTO usage_ledger VALUES ('t',0,'round',3,4,5,1,6)")
            schema = dict(db.execute("SELECT name,sql FROM sqlite_master WHERE type='table'"))
            assert set(schema) == {*LEGACY_TABLES, "delivery_baseline", "usage_ledger"}
    with JobStore(path).transaction(write=True) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == job_schema.VERSION
        upgraded = dict(db.execute("SELECT name,sql FROM sqlite_master WHERE type='table'"))
        assert schema.items() <= upgraded.items()
        assert {
            name: tuple(db.execute(f"SELECT * FROM {name}").fetchone()) for name in LEGACY_TABLES
        } == original
        assert tuple(db.execute("SELECT * FROM delivery_baseline").fetchone()) == (
            "t",
            1,
            "output",
            None,
        )
        assert tuple(db.execute("SELECT * FROM usage_ledger").fetchone()) == (
            "t",
            0,
            "round",
            3,
            4,
            5,
            1,
            6,
        )
        db.execute("INSERT INTO user_limits VALUES ('p',?, 'three steps','turn')", ('{"steps":3}',))
        db.execute(
            "INSERT INTO handoffs VALUES ('t',0,'[]','[]','[]','inspect',NULL,'budget.steps',0)"
        )
        db.execute(
            "INSERT INTO observations VALUES ('t',1,'edit','output',NULL,'changed','o-observed')"
        )
        for kind in ("repeat", "stuck"):
            db.execute("INSERT INTO watch_reports VALUES ('t',0,?,?)", (kind, f"o-{kind}"))
        for table in ("handoffs", "watch_reports"):
            with pytest.raises(sqlite3.IntegrityError, match="immutable"):
                db.execute(f"UPDATE {table} SET task=task")
            with pytest.raises(sqlite3.IntegrityError, match="immutable"):
                db.execute(f"DELETE FROM {table}")
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            db.execute("INSERT INTO watch_reports VALUES ('t',1,'repeat','o-missing')")
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            db.execute(
                "INSERT INTO observations VALUES ('t',2,'edit','output',NULL,'missing','o-missing')"
            )
    with JobStore(path).transaction() as db:
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert dict(db.execute("SELECT kind,ref FROM watch_reports")) == {
            "repeat": "o-repeat",
            "stuck": "o-stuck",
        }
        assert db.execute("SELECT confirmed FROM handoffs").fetchone()[0] == 0
        assert db.execute("SELECT quote FROM user_limits").fetchone()[0] == "three steps"
        assert db.execute("SELECT ref FROM observations").fetchone()[0] == "o-observed"
        assert tuple(db.execute("SELECT * FROM results").fetchone()) == original["results"]


def test_v3_upgrade_keeps_unbound_orders_and_freezes_new_identities_atomically(
    tmp_path, monkeypatch
):
    path = tmp_path / "v3.sqlite"
    with monkeypatch.context() as patch:
        patch.setattr(job_schema, "VERSION", 3)
        with JobStore(path).transaction(write=True) as db:
            db.execute("INSERT INTO plans VALUES ('p','owner','turn','goal','{}','active',NULL,0)")
            db.execute("INSERT INTO tasks VALUES ('t','p','task','{}','planned',0,NULL,NULL,NULL)")
            schema = dict(db.execute("SELECT name,sql FROM sqlite_master WHERE type='table'"))
    before = path.read_bytes()
    with monkeypatch.context() as patch:
        patch.setitem(job_schema.MIGRATIONS, 4, job_schema.MIGRATIONS[4] + "invalid sql;")
        with pytest.raises(DomainError):
            JobStore(path)
    assert path.read_bytes() == before
    from core.fusion.task.job_store import task_of, task_view

    monkeypatch.setattr(job_schema, "VERSION", 4)
    with JobStore(path).transaction() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 4
        upgraded = dict(db.execute("SELECT name,sql FROM sqlite_master WHERE type='table'"))
        assert schema.items() <= upgraded.items() and upgraded.keys() - schema.keys() == {
            "task_identity"
        }
        assert not db.execute("SELECT 1 FROM task_identity").fetchall()
        assert task_view(task_of(db, "owner", "t"))["identity"] == "Coder"
        fields = {row[1]: row[3] for row in db.execute("PRAGMA table_info(task_identity)")}
        assert fields["identity"] == fields["version"] == 1
        (fk,) = db.execute("PRAGMA foreign_key_list(task_identity)").fetchall()
        assert tuple(fk)[2:5] == ("tasks", "task", "id")


def test_v4_upgrade_keeps_legacy_results_and_attaches_immutable_shell_changes(
    tmp_path, monkeypatch
):
    path = tmp_path / "v4.sqlite"
    with monkeypatch.context() as patch:
        patch.setattr(job_schema, "VERSION", 4)
        with JobStore(path).transaction(write=True) as db:
            db.execute("INSERT INTO plans VALUES ('p','owner','turn','goal','{}','active',NULL,0)")
            db.execute(
                "INSERT INTO tasks VALUES ('t','p','task','{}','completed',1,NULL,NULL,NULL)"
            )
            db.execute("INSERT INTO results VALUES ('t',0,'{}')")
    before = path.read_bytes()
    with monkeypatch.context() as patch:
        patch.setitem(job_schema.MIGRATIONS, 5, job_schema.MIGRATIONS[5] + "invalid sql;")
        with pytest.raises(DomainError):
            JobStore(path)
    assert path.read_bytes() == before
    with JobStore(path).transaction(write=True) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 5
        assert db.execute("SELECT facts FROM results").fetchone()[0] == "{}"
        assert not db.execute("SELECT 1 FROM shell_changes").fetchall()
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("INSERT INTO shell_changes VALUES ('t',1,'[]',1)")
        db.execute("INSERT INTO shell_changes VALUES ('t',0,'[]',1)")
        for sql in ("UPDATE shell_changes SET incomplete=0", "DELETE FROM shell_changes"):
            with pytest.raises(sqlite3.IntegrityError, match="immutable"):
                db.execute(sql)


def test_v040_plan_writer_and_result_reader_on_upgraded_store(tmp_path):
    """Exercise 306345f plan_init and task_get_result SQL against current protocol writes."""

    async def run():
        path = tmp_path / "shared.sqlite"
        driver = _Driver()
        api = _api(path, driver)
        plan, task, _ = await _plan(api)
        ticket = _queue(api, task)
        assert await api.task_push(task) == 0
        facts = _formal("completed")
        assert record_result(api, ticket, facts) == 0
        old_plan, old_task = "oldplan000000001", "oldtask000000001"
        with closing(sqlite3.connect(path)) as db:
            db.execute("PRAGMA foreign_keys=ON")
            db.executescript(
                (Path(__file__).parent / "fixtures" / "job-store-v040.sql").read_text(
                    encoding="utf-8"
                )
            )
            db.execute("BEGIN IMMEDIATE")
            raw = db.execute(
                "SELECT facts FROM results WHERE task=? AND run_turn=?", (task, 0)
            ).fetchone()[0]
            assert json.loads(raw) == {"task_id": task, "run_turn": 0, **facts}
            spec = db.execute(
                "SELECT specification FROM tasks WHERE plan=? AND id=?", (plan, task)
            ).fetchone()[0]
            db.execute(
                "INSERT INTO plans(id,owner,user_turn,goal,constraints_json,state) VALUES(?,?,?,?,?,'planning')",
                (old_plan, api.owner, api.user_turn, "Old writer", "{}"),
            )
            db.execute(
                "INSERT INTO tasks(id,plan,name,specification,state) VALUES(?,?,?,?,'planned')",
                (old_task, old_plan, "a", spec),
            )
            db.commit()
        reopened = _api(path, driver)
        legacy = _get_plan(reopened, old_plan)["tasks"][0]
        assert legacy["task_id"] == old_task
        assert (legacy["identity"], legacy["identity_version"]) == ("Coder", 0)
        ticket = _queue(reopened, old_task)
        assert await reopened.task_push(old_task) == 0
        assert record_result(reopened, ticket, facts) == 0
        assert reopened.task_get_result(old_task, 0)[1]["outcome"] == "completed"
        with reopened.store.transaction() as db:
            assert db.execute("PRAGMA user_version").fetchone()[0] == job_schema.VERSION
            assert db.execute("PRAGMA foreign_key_check").fetchall() == []
            assert (
                db.execute("SELECT facts FROM results WHERE task=?", (task,)).fetchone()[0] == raw
            )

    asyncio.run(run())


def test_v3_failure_after_trigger_creation_rolls_back_to_v2(tmp_path, monkeypatch):
    path = tmp_path / "failed.sqlite"
    with monkeypatch.context() as patch:
        patch.setattr(job_schema, "VERSION", 2)
        with JobStore(path).transaction(write=True) as db:
            db.execute("INSERT INTO plans VALUES ('p','owner','turn','goal','{}','active',NULL,0)")
    original = path.read_bytes()
    with monkeypatch.context() as patch:
        patch.setattr(
            job_schema,
            "MIGRATIONS",
            {**job_schema.MIGRATIONS, 3: job_schema.MIGRATIONS[3] + "invalid sql;"},
        )
        with pytest.raises(DomainError) as caught:
            JobStore(path)
        assert (caught.value.code, caught.value.reason) == (507, "fusion.store.migration_failed")
    assert path.read_bytes() == original
    with JobStore(path).transaction() as db:
        assert db.execute("SELECT goal FROM plans").fetchone()[0] == "goal"
        assert db.execute("SELECT * FROM watch_reports").fetchall() == []


def test_schema_failure_rolls_back_ddl_version_and_original_bytes(tmp_path, monkeypatch):
    """A failed later migration cannot commit the preceding DDL or a version increment."""

    path = tmp_path / "ledger.sqlite"
    monkeypatch.setattr(job_schema, "VERSION", 1)
    JobStore(path)
    original = path.read_bytes()
    monkeypatch.setattr(job_schema, "VERSION", 3)
    monkeypatch.setattr(
        job_schema, "MIGRATIONS", {2: "CREATE TABLE probe (id INTEGER);\n", 3: "not valid sql;\n"}
    )
    with pytest.raises(DomainError) as caught:
        JobStore(path)
    assert caught.value.code == 507
    assert caught.value.reason == "fusion.store.migration_failed"
    assert path.read_bytes() == original
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 1
        assert not db.execute("SELECT name FROM sqlite_master WHERE name='probe'").fetchall()


def test_migration_statements_preserve_triggers_and_allow_inline_sql(tmp_path):
    """SQLite statement boundaries come from its parser, not from a newline convention."""

    store = JobStore(tmp_path / "statements.sqlite")
    with store.transaction(write=True) as db:
        job_schema.execute_statements(
            db, "CREATE TABLE probe (id INTEGER); INSERT INTO probe VALUES (1);"
        )
        job_schema.execute_statements(
            db,
            """
CREATE TRIGGER probe_log AFTER INSERT ON probe
BEGIN UPDATE probe SET id=id+10 WHERE id=NEW.id; END;
INSERT INTO probe VALUES (2);
""",
        )
        assert [row[0] for row in db.execute("SELECT id FROM probe ORDER BY id")] == [1, 12]


def test_newer_additive_store_remains_readable_and_writable(tmp_path):
    """The migration entry point does not invent a version-based write prohibition."""

    path = tmp_path / "future.sqlite"
    store = JobStore(path)
    with store.transaction(write=True) as db:
        db.execute("CREATE TABLE future_data (value TEXT)")
        db.execute("PRAGMA user_version=9")
    reopened = JobStore(path)
    with reopened.transaction(write=True) as db:
        db.execute(
            "INSERT INTO plans VALUES (?,?,?,?,?,?,?,?)",
            ("p", "o", "u", "goal", "{}", "active", None, 0),
        )
        db.execute("INSERT INTO future_data VALUES ('preserved')")
    with reopened.transaction() as db:
        assert db.execute("SELECT goal FROM plans").fetchone()[0] == "goal"
        assert db.execute("SELECT value FROM future_data").fetchone()[0] == "preserved"
        assert db.execute("PRAGMA user_version").fetchone()[0] == 9
