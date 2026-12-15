# --------------------------------------------------------------------------
# Info      :   Upgrade the additive Fusion ledger schema in one transaction.
# Author    :   WittyCode contributors
# Date      :   2026-12-10
# Guide     :   JobStore passes the version-one DDL; do not use executescript inside a transaction.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Transactional, additive schema versions for old and new work-order ledgers."""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping

VERSION = 5
MIGRATIONS: Mapping[int, str] = {
    2: """
CREATE TABLE IF NOT EXISTS delivery_baseline (
    task TEXT NOT NULL, generation INTEGER NOT NULL, path TEXT NOT NULL, sha256 TEXT,
    PRIMARY KEY(task, generation, path),
    FOREIGN KEY(task, generation) REFERENCES dispatch(task, generation)
);
CREATE TABLE IF NOT EXISTS usage_ledger (
    task TEXT NOT NULL, run_turn INTEGER NOT NULL, kind TEXT NOT NULL CHECK (kind IN ('round','wrapup')),
    steps INTEGER, seconds INTEGER, tokens INTEGER, tokens_known INTEGER NOT NULL,
    approval_seconds INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(task, run_turn, kind), FOREIGN KEY(task, run_turn) REFERENCES results(task, run_turn)
);
CREATE TRIGGER IF NOT EXISTS delivery_baseline_no_update BEFORE UPDATE ON delivery_baseline
BEGIN SELECT RAISE(ABORT, 'delivery baseline is immutable'); END;
CREATE TRIGGER IF NOT EXISTS delivery_baseline_no_delete BEFORE DELETE ON delivery_baseline
BEGIN SELECT RAISE(ABORT, 'delivery baseline is immutable'); END;
CREATE TRIGGER IF NOT EXISTS usage_ledger_no_update BEFORE UPDATE ON usage_ledger
BEGIN SELECT RAISE(ABORT, 'usage ledger is immutable'); END;
CREATE TRIGGER IF NOT EXISTS usage_ledger_no_delete BEFORE DELETE ON usage_ledger
BEGIN SELECT RAISE(ABORT, 'usage ledger is immutable'); END;
""",
    3: """
CREATE TABLE IF NOT EXISTS user_limits (
    plan TEXT PRIMARY KEY REFERENCES plans(id), limits TEXT NOT NULL,
    quote TEXT NOT NULL, user_turn TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS handoffs (
    task TEXT NOT NULL, run_turn INTEGER NOT NULL, completed TEXT NOT NULL,
    remaining TEXT NOT NULL, evidence TEXT NOT NULL, next TEXT NOT NULL,
    need_steps INTEGER, reason TEXT NOT NULL, confirmed INTEGER NOT NULL,
    PRIMARY KEY(task, run_turn), FOREIGN KEY(task, run_turn) REFERENCES results(task, run_turn)
);
CREATE TABLE IF NOT EXISTS observations (
    task TEXT NOT NULL, generation INTEGER NOT NULL, call TEXT NOT NULL, path TEXT NOT NULL,
    before TEXT, after TEXT NOT NULL, ref TEXT NOT NULL,
    PRIMARY KEY(task, generation, call, path),
    FOREIGN KEY(task, generation) REFERENCES dispatch(task, generation)
);
CREATE TABLE IF NOT EXISTS watch_reports (
    task TEXT NOT NULL, run_turn INTEGER NOT NULL, kind TEXT NOT NULL CHECK (kind IN ('repeat','stuck')),
    ref TEXT NOT NULL, PRIMARY KEY(task, run_turn, kind),
    FOREIGN KEY(task, run_turn) REFERENCES results(task, run_turn)
);
CREATE TRIGGER IF NOT EXISTS handoffs_no_update BEFORE UPDATE ON handoffs
BEGIN SELECT RAISE(ABORT, 'handoff is immutable'); END;
CREATE TRIGGER IF NOT EXISTS handoffs_no_delete BEFORE DELETE ON handoffs
BEGIN SELECT RAISE(ABORT, 'handoff is immutable'); END;
CREATE TRIGGER IF NOT EXISTS watch_reports_no_update BEFORE UPDATE ON watch_reports
BEGIN SELECT RAISE(ABORT, 'watch report is immutable'); END;
CREATE TRIGGER IF NOT EXISTS watch_reports_no_delete BEFORE DELETE ON watch_reports
BEGIN SELECT RAISE(ABORT, 'watch report is immutable'); END;
""",
    4: """
CREATE TABLE IF NOT EXISTS task_identity (
    task TEXT PRIMARY KEY REFERENCES tasks(id), identity TEXT NOT NULL, version INTEGER NOT NULL
);
""",
    5: """
CREATE TABLE IF NOT EXISTS shell_changes (
    task TEXT NOT NULL, run_turn INTEGER NOT NULL, paths TEXT NOT NULL, incomplete INTEGER NOT NULL,
    PRIMARY KEY(task, run_turn), FOREIGN KEY(task, run_turn) REFERENCES results(task, run_turn)
);
CREATE TRIGGER IF NOT EXISTS shell_changes_no_update BEFORE UPDATE ON shell_changes
BEGIN SELECT RAISE(ABORT, 'shell changes are immutable'); END;
CREATE TRIGGER IF NOT EXISTS shell_changes_no_delete BEFORE DELETE ON shell_changes
BEGIN SELECT RAISE(ABORT, 'shell changes are immutable'); END;
""",
}


def execute_statements(db: sqlite3.Connection, script: str) -> None:
    """Execute DDL including trigger bodies without sqlite3.executescript's implicit commit."""

    statement = ""
    for character in script:
        statement += character
        if character == ";" and sqlite3.complete_statement(statement):
            db.execute(statement)
            statement = ""
    if statement.strip():
        db.execute(statement)


def migrate(db: sqlite3.Connection, initial_sql: str) -> None:
    """Upgrade empty or 0.4.0 ledgers and leave newer additive versions writable."""

    db.execute("BEGIN IMMEDIATE")
    try:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            execute_statements(db, initial_sql)
            version = 1
            db.execute("PRAGMA user_version=1")
        for target in range(version + 1, VERSION + 1):
            execute_statements(db, MIGRATIONS[target])
            db.execute(f"PRAGMA user_version={target}")
        db.commit()
    except BaseException:
        db.rollback()
        raise
