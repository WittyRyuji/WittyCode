# --------------------------------------------------------------------------
# Info      :   Derive implementation dependencies from declared artifact contracts.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-09
# Guide     :   Use the owning subsystem to bind this module to a project or turn.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Derive implementation dependencies from declared artifact contracts.

This pure calculation does not freeze a plan or authorize a dispatch.
"""

import hashlib
import os
from pathlib import Path, PureWindowsPath

from core.tool.local_file import open_local
from core.fusion.job_store import DomainError, identifier
from core.fusion.router import check_deps


def _artifact(row, *, input_item, verified_sources):
    if not isinstance(row, dict) or set(row) not in (
        ({"artifact", "contract"}, {"artifact", "contract", "source"})
        if input_item
        else ({"artifact", "contract"},)
    ):
        raise ValueError("Artifact requires artifact and contract; only inputs may have a source")
    path, contract = row["artifact"], row["contract"]
    if not isinstance(path, str) or not path or "\\" in path:
        raise ValueError("Artifact must be a normalized project-relative file")
    parts = path.split("/")
    if any(
        not p
        or p in (".", "..")
        or p != p.strip()
        or p.endswith(".")
        or any(c in '<>:"|?*' or ord(c) < 32 for c in p)
        or PureWindowsPath(p).is_reserved()
        for p in parts
    ):
        raise ValueError("Artifact must be a normalized project-relative file")
    if not isinstance(contract, str) or not contract.strip() or contract != contract.strip():
        raise ValueError("Artifact contract must be a nonempty interface identifier")
    if "source" in row:
        source = row["source"]
        if (
            not isinstance(source, dict)
            or set(source) != {"path", "line"}
            or source["path"] != path
            or type(source["line"]) is not int
            or (source["path"], source["line"]) not in verified_sources
        ):
            raise ValueError(f"Unverified source for {path}: {contract}")
    return path, contract


def derive(tasks, verified_sources):
    """Return copied tasks and edge reasons, or reject an ambiguous implementation graph."""
    if len({task["id"] for task in tasks}) != len(tasks):
        raise ValueError("Task local ids must be unique")
    producers = {}
    spellings = {}
    for task in tasks:
        for path in [
            *task.get("paths", ()),
            *(
                i.get("artifact")
                for key in ("inputs", "outputs")
                for i in (task.get(key) or [])
                if isinstance(i, dict)
            ),
        ]:
            if isinstance(path, str) and spellings.setdefault(path.casefold(), path) != path:
                raise ValueError(f"Ambiguous file spelling or write overlap: {path}")
        for field in ("inputs", "outputs"):
            if not isinstance(task.get(field), list):
                raise ValueError(f"Task {task['id']} requires {field}")
        for output in task["outputs"]:
            key = _artifact(output, input_item=False, verified_sources=verified_sources)
            if key in producers:
                raise ValueError(f"Ambiguous producers for {key[0]}: {key[1]}")
            producers[key] = [task["id"]]
    edges = []
    result = []
    for task in tasks:
        deps = list(dict.fromkeys(task.get("deps", [])))
        for dep in deps:
            edges.append({"from": dep, "to": task["id"], "reason": "declared"})
        for item in task["inputs"]:
            key = _artifact(item, input_item=True, verified_sources=verified_sources)
            providers = producers.get(key, [])
            if not providers and any(path == key[0] for path, _ in producers):
                raise ValueError(f"Contract conflict for {key[0]}: {key[1]}")
            if len(providers) > 1:
                raise ValueError(f"Ambiguous producers for {key[0]}: {key[1]}")
            if providers:
                producer = providers[0]
                if producer == task["id"]:
                    raise ValueError(f"Task {producer} consumes its own output {key[0]}")
                if producer not in deps:
                    deps.append(producer)
                edges.append(
                    {
                        "from": producer,
                        "to": task["id"],
                        "reason": "artifact",
                        "artifact": key[0],
                        "contract": key[1],
                    }
                )
            elif "source" not in item:
                raise ValueError(f"No source or producer for {key[0]}: {key[1]}")
        result.append({**task, "deps": deps})
    if problem := check_deps(result):
        raise ValueError(problem)
    dependencies = {task["id"]: set(task["deps"]) for task in result}

    def follows(task, other):
        pending, seen = list(dependencies[task]), set()
        while pending:
            current = pending.pop()
            if current == other:
                return True
            if current not in seen:
                seen.add(current)
                pending.extend(dependencies[current])
        return False

    for index, left in enumerate(result):
        for right in result[index + 1 :]:
            for a in left.get("paths", []):
                for b in right.get("paths", []):
                    if (a == b or a.startswith(b + "/") or b.startswith(a + "/")) and not (
                        follows(left["id"], right["id"]) or follows(right["id"], left["id"])
                    ):
                        raise ValueError(
                            f"Unordered write overlap: {left['id']} {right['id']} {a} {b}"
                        )
    return result, edges


def with_checks(tasks, reasons):
    """Checks consume the delivery, and only its consumers wait for those checks."""
    reasons = list(reasons)
    checks = {}
    for t in tasks:
        if parent := t.get("target"):
            checks.setdefault(parent, []).append(t["id"])
            reasons.append({"from": parent, "to": t["id"], "reason": "delivery for review"})
    for t in tasks:
        if t.get("check"):
            continue
        for parent in list(t["deps"]):
            for check in checks.get(parent, []):
                t["deps"].append(check)
                reasons.append({"from": check, "to": t["id"], "reason": "contract acceptance"})
    if problem := check_deps(tasks):
        raise ValueError(problem)
    return tasks, reasons


def fingerprint(project, path):
    if not project:
        return None
    try:
        with os.fdopen(open_local(Path(project), tuple(path.split("/"))), "rb") as stream:
            data = stream.read(8 * 1024 * 1024 + 1)
        return hashlib.sha256(data).hexdigest() if len(data) <= 8 * 1024 * 1024 else None
    except (OSError, RuntimeError, ValueError):
        return None


def freeze(tasks, ids, reasons, project):
    existing = {}
    for t in tasks:
        for item in t.get("inputs", []):
            if "source" in item and not any(
                e.get("artifact") == item["artifact"] and e["to"] == t["id"] for e in reasons
            ):
                path = item["artifact"]
                digest = fingerprint(project, path)
                if not digest:
                    raise DomainError(409, f"Cannot verify existing contract file {path}")
                existing.setdefault(ids[t["id"]], {})[path] = digest
    return {
        "state": "frozen",
        "version": identifier(),
        "deps": {ids[t["id"]]: [ids[p] for p in t["deps"]] for t in tasks},
        "edges": [{**e, "from": ids[e["from"]], "to": ids[e["to"]]} for e in reasons],
        "existing": existing,
    }
