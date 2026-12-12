# --------------------------------------------------------------------------
# Info      :   Check only the named deliveries and receipts of a frozen work item.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   A changed file without a matching author receipt is not proof of completion.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Local observations may aid recovery; only an attributable write receipt proves delivery."""

from __future__ import annotations

import hashlib
from pathlib import Path

from core.fusion.plan.verification_case import progress_id
from core.fusion.task.write_scope import canonical, logical


def file_fact(project, relative):
    """A bounded read-only observation, not proof that an interrupted operation succeeded."""

    try:
        raw = logical(relative)
        if canonical(project, raw) != raw:
            return None
        path = project / raw
        with path.open("rb") as stream:
            data = stream.read(512 * 1024 + 1)
        if len(data) <= 512 * 1024:
            return {
                "path": Path(path.relative_to(project)).as_posix(),
                "fingerprint": progress_id(relative, data),
            }
    except FileNotFoundError:
        return {"path": relative, "fingerprint": "absent"}
    except (OSError, ValueError, RuntimeError):
        pass
    return None


def artifact_facts(project: Path, unit):
    """Fingerprint only the named deliveries, never enumerate a workspace to infer ownership."""

    facts = {}
    for path in unit.get("artifacts", ()):
        facts[path] = None
        try:
            if canonical(project, path) != path or not any(
                path == p or path.startswith(p + "/") for p in unit["paths"]
            ):
                continue
            target = project / path
            if target.is_file():
                with target.open("rb") as stream:
                    facts[path] = hashlib.file_digest(stream, "sha256").hexdigest()
            elif not target.exists():
                facts[path] = "absent"
        except (ValueError, OSError, RuntimeError):
            pass  # An inaccessible target is neither a baseline nor a delivery.
    return facts


def verify_delivery(project: Path, unit, case, stage, journal):
    required = unit.get("artifacts", ())
    if stage != "worker":
        expected = case["receipts"].get("worker", {}).get("artifacts", {})
        current = artifact_facts(project, {**unit, "artifacts": expected})
        if current != expected or any(path not in current for path in required):
            return {}, "Required artifact changed since author delivery."
        if not current and unit["paths"] and unit.get("work_type", "execute") == "execute":
            return {}, "No confirmed change in the frozen write scope."
        return current, ""
    if not required and (not unit["paths"] or unit.get("work_type", "execute") != "execute"):
        return {}, ""
    # A side effect, including a successful shell command, is not a receipt for particular bytes.
    # Use the digest from *inside* create/edit, never infer authorship from two workspace snapshots.
    if not journal:
        return {}, "No confirmed change in the frozen write scope."
    writes, first, revision_start = {}, {}, {}
    for attempt in [
        *(h.get("journal", {}) for h in case.get("history", ()) if h["stage"] == stage),
        journal,
    ]:
        if not attempt or any(
            attempt.get(k) != journal.get(k) for k in ("expert", "session", "generation")
        ):
            continue
        for row in attempt.get("calls", {}).values():
            w = row.get("write")
            if row.get("status") == "done" and w and w["before"] != w["after"]:
                path = w["path"]
                first.setdefault(path, w["before"])
                writes[path] = w["after"]
                if attempt["revision"] == case["revision"]:
                    revision_start.setdefault(path, w["before"])
    current = artifact_facts(project, {**unit, "artifacts": required or writes})
    problem = _delivery_problem({p: current[p] for p in required}, case, stage)
    if problem:
        return {}, problem
    proved = {p: v for p, v in current.items() if v and v == writes.get(p) and v != first.get(p)}
    if any(p not in proved for p in required) or not any(
        p in proved and proved[p] != v for p, v in revision_start.items()
    ):
        return {}, "No confirmed change in the frozen write scope."
    return proved, ""


def _delivery_problem(current, case, stage):
    before = case.get("artifactBaseline", {})
    for path, value in current.items():
        if not value or value == "absent":
            return f"Required artifact missing: {path}"
        if not before.get(path) or before[path] == value:
            return f"Required artifact not produced by this work: {path}"
        if (
            stage != "worker"
            and (case["receipts"].get("worker", {}).get("artifacts") or {}).get(path) != value
        ):
            return f"Required artifact changed since author delivery: {path}"
    if current and stage == "worker" and current == case.get("repairBaseline"):
        return "The required artifacts are unchanged since the repair finding."
    return ""
