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

import os
from collections.abc import Mapping, Sequence
from pathlib import Path, PureWindowsPath
from typing import Any

from core.tool.local_file import fingerprint, open_local
from core.fusion.errors import WittyFusionError
from core.fusion.task.job_store import DomainError, identifier


def check_deps(records: Sequence[Mapping[str, Any]]) -> str:
    problem = dependency_error(records)
    return str(problem.to_payload()["ErrorMsg"]) if problem else ""


def dependency_error(records: Sequence[Mapping[str, Any]]) -> WittyFusionError | None:
    """Deps must point at items frozen in the same session and form no cycles, including across prior freezes."""
    known = {record["id"] for record in records}
    for record in records:
        dangling = [dep for dep in record["deps"] if dep not in known]
        if dangling:
            return WittyFusionError(
                "fusion.allocation.dangling",
                params={"item": record["id"], "dependencies": ", ".join(dangling)},
                sent="no",
            )
        if record["id"] in record["deps"]:
            return WittyFusionError(
                "fusion.allocation.self_reference", params={"item": record["id"]}, sent="no"
            )
    deps = {record["id"]: record["deps"] for record in records}
    done: set[str] = set()
    for record in records:  # Iterative DFS: a dependency chain can outgrow the recursion limit.
        visiting = {record["id"]}
        stack = [(record["id"], iter(deps.get(record["id"], ())))]
        while stack:
            node, edges = stack[-1]
            for dep in edges:
                if dep in done:
                    continue
                if dep in visiting:
                    return WittyFusionError("fusion.allocation.cycle", sent="no")
                visiting.add(dep)
                stack.append((dep, iter(deps.get(dep, ()))))
                break
            else:
                stack.pop()
                visiting.discard(node)
                done.add(node)
    return None


def _artifact(row):
    if not isinstance(row, dict) or set(row) != {"artifact", "contract"}:
        raise ValueError("Artifact requires artifact and contract")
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
    return path, contract


def derive(tasks, project=None):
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
            key = _artifact(output)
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
            key = _artifact(item)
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
            else:
                try:
                    with os.fdopen(open_local(Path(project), tuple(key[0].split("/"))), "rb"):
                        pass
                except (OSError, TypeError, ValueError) as error:
                    raise ValueError(
                        f"No existing file or producer for {key[0]}: {key[1]}"
                    ) from error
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
                            f"Unordered write overlap: tasks {left['id']} and {right['id']} both "
                            f"write {a if a == b else a + ' and ' + b}. paths lists only the files "
                            "a task writes (files it only reads belong in inputs); order writers of "
                            "the same file with deps"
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


def freeze(tasks, ids, reasons, project):
    existing = {}
    for t in tasks:
        for item in t.get("inputs", []):
            if not any(
                e.get("artifact") == item["artifact"] and e["to"] == t["id"] for e in reasons
            ):
                path = item["artifact"]
                digest = fingerprint(project, path)
                if not digest:
                    raise DomainError(
                        "fusion.order.contract_read",
                        model_message=f"Cannot verify existing contract file {path}",
                    )
                existing.setdefault(ids[t["id"]], {})[path] = digest
    return {
        "state": "frozen",
        "version": identifier(),
        "deps": {ids[t["id"]]: [ids[p] for p in t["deps"]] for t in tasks},
        "edges": [{**e, "from": ids[e["from"]], "to": ids[e["to"]]} for e in reasons],
        "existing": existing,
    }
