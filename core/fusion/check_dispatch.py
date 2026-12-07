# --------------------------------------------------------------------------
# Info      :   Start the Runner and QualitySampler checks of a completed work order, on Main's behalf.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-08
# Guide     :   Main never joins or pushes a check; this is the only way one starts.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Start the Runner and QualitySampler checks of a completed work order, on Main's behalf.

``plan_init`` adds the checks a writing task gets as planned tasks of their own, each frozen on another model
(``review_seat``). Once the task's formal result is ``completed`` this module gives each check what it is to check
(the delivered task and its result, the author's model) and starts it exactly as Main would start a task; Main reads
its result like any other. A task that did not complete is not checked.
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any

from core.fusion.job_store import DomainError, encode, task_of
from core.fusion.task_budget import task_budget
from core.fusion.task_get_result import latest_result
from core.fusion.task_join import task_join

if TYPE_CHECKING:
    from core.fusion.protocol import FusionProtocol

log = logging.getLogger(__name__)


def _prepare(api: FusionProtocol, target: str) -> list[str]:
    with api.store.transaction(write=True) as db:
        task = task_of(db, api.owner, target)
        result = latest_result(db, target)
        if result is None or result.get("outcome") != "completed":
            return []
        author = db.execute("SELECT model FROM order_seats WHERE task=?", (target,)).fetchone()
        spec = json.loads(task["specification"])
        subject = {
            "goal": spec.get("goal", ""),
            "acceptance": spec.get("acceptance", ""),
            "paths": spec.get("paths", []),
            "completed": result.get("completed", []),
            "reason": result.get("reason", ""),
            "author": author["model"] if author is not None else "",
        }
        checks = []
        for row in db.execute(
            "SELECT id,specification FROM tasks WHERE plan=? AND state='planned'", (task["plan"],)
        ).fetchall():
            facts = json.loads(row["specification"])
            if facts.get("check") and facts.get("target") == target:
                db.execute(
                    "UPDATE tasks SET specification=?, estimate=NULL WHERE id=?",
                    (encode({**facts, "subject": subject}), row["id"]),
                )
                checks.append(row["id"])
        return checks


async def dispatch_checks(api: FusionProtocol, target: str) -> list[tuple[str, Any]]:
    """Start every planned check of ``target`` once it completed: ``(check id, task_push receipt)`` each."""

    started: list[tuple[str, Any]] = []
    for check in _prepare(api, target):
        try:
            task_join(api, check, internal=True)
            task_budget(api, check, 1)
        except DomainError as error:
            started.append((check, [error.code, str(error)]))
            continue
        started.append((check, await api.task_push(check)))
    return started
