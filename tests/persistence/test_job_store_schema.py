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

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from core.fusion.task.job_store import DomainError, JobStore
from core.fusion.task import job_schema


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
        assert tables == {*LEGACY_TABLES, "delivery_baseline", "usage_ledger"}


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
