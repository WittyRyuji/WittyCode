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

VERSION = 2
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
"""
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
