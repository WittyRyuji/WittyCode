# --------------------------------------------------------------------------
# Info      :   Check readiness, dependency evidence and fixed authorization.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   An estimate is never a grant and a read is never a dispatch.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Read-only authorization checks immediately before claiming a task push."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Mapping
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Any

from core.fusion.task.job_store import DomainError, execution_view

if TYPE_CHECKING:
    from core.fusion.protocol import FusionProtocol


def resolve_write_paths(project: Path, paths: Iterable[str]) -> tuple[Path, ...]:
    """Bind concrete project-relative paths to their physical targets before any dispatch."""

    try:
        root = project.resolve(strict=True)
        resolved = []
        for raw in paths:
            if not isinstance(raw, str):
                raise ValueError
            parts = raw.replace("\\", "/").split("/")
            if any(
                part in ("", ".", "..")
                or part != part.strip()
                or part.endswith(".")
                or any(char in '<>:"|?*' or ord(char) < 32 for char in part)
                or PureWindowsPath(part).is_reserved()
                for part in parts
            ):
                raise ValueError
            target = root.joinpath(*parts).resolve()
            if target == root or not target.is_relative_to(root):
                raise ValueError
            resolved.append(target)
        return tuple(dict.fromkeys(resolved))
    except (OSError, RuntimeError, ValueError) as error:
        raise DomainError(409, "Work-order paths must be contained in the project") from error


def verify(
    db: sqlite3.Connection,
    api: FusionProtocol,
    task: sqlite3.Row,
    estimate: Mapping[str, int],
    previous: Mapping[str, Any] | None,
) -> None:
    """Refuse any new dispatch that lacks plan membership, scope, budget or evidence."""

    if api.stopped:
        raise DomainError(409, "The Main turn that requested this dispatch was stopped")
    if (
        task["held"]
        or task["user_turn"] != api.user_turn
        or task["plan_state"] not in ("planning", "active")
    ):
        raise DomainError(409, "This plan must be reconciled and writable before dispatch")
    if not db.execute(
        "SELECT 1 FROM members WHERE plan=? AND task=?", (task["plan"], task["id"])
    ).fetchone():
        raise DomainError(409, "Task is not joined to its plan")
    from core.fusion.contract_receipts import current_graph, verify_inputs

    flow = getattr(api, "flow", None)
    if flow is not None and (problem := flow.dispatch_problem(db, task)):
        raise DomainError(409, problem)
    graph = current_graph(db, api, task, continuing=bool(previous and previous.get("checkpoint")))
    verify_inputs(db, api, task, graph)
    view = execution_view(db, task)
    for dependency in view["deps"]:
        row = db.execute(
            "SELECT state FROM tasks WHERE id=? AND plan=?", (dependency, task["plan"])
        ).fetchone()
        if row is None or row["state"] != "completed":
            raise DomainError(409, f"Dependency {dependency} has not completed")
    if previous is not None:
        if previous["outcome"] != "paused" or not previous.get("checkpoint"):
            raise DomainError(409, "Only a paused task with a valid checkpoint may continue")
        if not api.driver.checkpoint_valid(previous):
            raise DomainError(409, "The paused task checkpoint is not valid for dispatch")
    if not api.driver.authorize(view, estimate):
        raise DomainError(409, "Task exceeds the current authorization or execution allowance")
