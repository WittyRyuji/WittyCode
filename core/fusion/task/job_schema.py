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

VERSION = 1
MIGRATIONS: Mapping[int, str] = {}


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
