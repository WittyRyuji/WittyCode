# --------------------------------------------------------------------------
# Info      :   Attach an enqueued task to its current plan.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Internal only; never dispatch work or grant authority here.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Internal plan membership commit shared by enqueue and takeover."""

from __future__ import annotations

import sqlite3


def plan_join(db: sqlite3.Connection, plan_id: str, task_id: str) -> None:
    """Record membership idempotently in the caller's durable transaction."""

    db.execute("INSERT OR IGNORE INTO members(plan,task) VALUES(?,?)", (plan_id, task_id))
