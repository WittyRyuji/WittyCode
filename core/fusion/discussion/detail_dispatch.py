# --------------------------------------------------------------------------
# Info      :   Dispatch Main's read-only detail questions within one user turn.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-09
# Guide     :   Use the owning subsystem to bind this module to a project or turn.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Dispatch Main's read-only detail questions within one user turn."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable, Mapping
from copy import deepcopy
from dataclasses import dataclass
from graphlib import CycleError, TopologicalSorter
from typing import Any

_LEVELS = ("L2", "L3")
_MAX_ATTEMPTS = 2
_Investigate = Callable[[Any, str, dict[str, Any], list[dict[str, Any]]], Awaitable[Any]]

GET_DETAIL_DECLARATION: dict[str, Any] = {
    "name": "get_detail",
    "description": (
        "Ask L2 or L3 to investigate specific questions using read-only project evidence. Give "
        "each question a stable id and list only its direct dependencies, all in this request. "
        "Independent questions run in parallel. Returns receipts with cited facts and unknowns; "
        "ready is true only if all questions are verified. Repeat unchanged questions to check "
        "an unknown once more; verified questions are reused. Do not treat unknowns as facts."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "questions": {
                "type": "array",
                "minItems": 1,
                "items": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string", "minLength": 1},
                        "question": {"type": "string", "minLength": 1},
                        "level": {"type": "string", "enum": list(_LEVELS)},
                        "deps": {"type": "array", "items": {"type": "string", "minLength": 1}},
                    },
                    "required": ["id", "question", "level", "deps"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["questions"],
        "additionalProperties": False,
    },
    "strict": False,
}


@dataclass(frozen=True, slots=True)
class _Question:
    id: str
    text: str
    level: str
    deps: tuple[str, ...]

    def payload(self) -> dict[str, Any]:
        return {"id": self.id, "question": self.text, "level": self.level, "deps": list(self.deps)}


@dataclass(eq=False, slots=True)
class _Work:
    id: str
    parents: tuple[_Work, ...]
    task: asyncio.Task[dict[str, Any]]
    attempts: int
    users: int = 0


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _parse(questions: Any) -> tuple[dict[str, _Question], tuple[str, ...]] | None:
    if not isinstance(questions, list) or not questions:
        return None
    specs: dict[str, _Question] = {}
    for question in questions:
        if not isinstance(question, Mapping) or question.keys() != {
            "id",
            "question",
            "level",
            "deps",
        }:
            return None
        qid, text, level, deps = (question[k] for k in ("id", "question", "level", "deps"))
        if (
            not _text(qid)
            or not _text(text)
            or level not in _LEVELS
            or not isinstance(deps, list)
            or not all(_text(dep) for dep in deps)
        ):
            return None
        spec = _Question(qid, text, level, tuple(sorted(set(deps))))
        if specs.setdefault(qid, spec) != spec:
            return None
    if any(dep not in specs for spec in specs.values() for dep in spec.deps):
        return None
    try:
        graph = TopologicalSorter({qid: spec.deps for qid, spec in specs.items()})
        order = tuple(graph.static_order())
    except CycleError:
        return None
    return specs, order


def _unknown(qid: str, reason: str) -> dict[str, Any]:
    return {"question_id": qid, "status": "unknown", "facts": [], "unknown": [reason]}


def _normalize(qid: str, result: Any) -> dict[str, Any]:
    if not isinstance(result, Mapping) or result.get("question_id") != qid:
        return _unknown(qid, "Detail seat did not return a receipt for this question.")
    status, facts, unknown = (result.get(k) for k in ("status", "facts", "unknown"))
    if (
        status not in ("verified", "unknown")
        or not isinstance(facts, list)
        or not isinstance(unknown, list)
    ):
        return _unknown(qid, "Detail seat returned an invalid receipt.")
    reasons = [reason for reason in unknown if _text(reason)]
    if len(reasons) != len(unknown):
        reasons.append("Detail seat returned an invalid unknown entry.")
    accepted: dict[tuple[str, int, str], dict[str, Any]] = {}
    for entry in facts:
        path, line, fact = (
            (entry.get("path"), entry.get("line"), entry.get("fact"))
            if isinstance(entry, Mapping)
            else (None, None, None)
        )
        if not _text(path) or type(line) is not int or line < 1 or not _text(fact):
            reasons.append("Detail seat returned an invalid fact citation.")
            continue
        accepted[path, line, fact] = {"path": path, "line": line, "fact": fact}
    negative = result.get("negative", [])
    if not isinstance(negative, list) or any(
        not isinstance(entry, Mapping)
        or entry.get("complete") is not True
        or not _text(entry.get("query_id"))
        or not _text(entry.get("under"))
        or entry.get("kind") not in ("no_match", "absent")
        for entry in negative
    ):
        reasons.append("Detail seat returned invalid negative coverage.")
        negative = []
    if not accepted and not negative:
        reasons.append(
            "No usable file and line evidence or complete negative coverage was returned."
        )
    if status == "unknown" and not reasons:
        reasons.append("Detail seat did not verify this question.")
    return {
        "question_id": qid,
        "status": "unknown" if reasons else "verified",
        "facts": list(accepted.values()),
        "unknown": list(dict.fromkeys(reasons)),
        **({"negative": deepcopy(negative)} if negative else {}),
    }


class DetailDispatch:
    """One instance per Main turn, used only from that turn's event loop."""

    def __init__(self, main: Any, *, investigate: _Investigate | None = None) -> None:
        """Use the injected investigator when provided; otherwise load the seat on demand."""
        self._main = main
        self._investigate = investigate
        self._queries = None
        self._specs: dict[str, _Question] = {}
        self._work: dict[str, _Work] = {}
        self._locations: dict[str, set[tuple[str, int]]] = {}
        self._evidence: dict[tuple[str, int], str | None] = {}  # None means conflicting excerpts.
        self._stopped = False

    def stop(self) -> None:
        """Close this turn to new work and cancel its tasks; active runs drain them."""
        self._stopped = True
        for work in self._work.values():
            if not work.task.done() and not work.task.cancelling():
                work.task.cancel()

    async def run(self, questions: list[dict[str, Any]]) -> dict[str, Any]:
        """Return receipts in input order, once per id; reject invalid batches before work."""
        parsed = None if self._stopped else _parse(questions)
        if parsed is None:
            return {"ready": False, "receipts": []}
        specs, order = parsed
        if any(self._specs.get(qid, spec) != spec for qid, spec in specs.items()):
            return {"ready": False, "receipts": []}
        self._specs.update(specs)

        selected: dict[str, _Work] = {}
        cached: dict[_Work, dict[str, Any]] = {}
        for qid in order:
            work = self._work.get(qid)
            parents = tuple(selected[dep] for dep in specs[qid].deps)
            # Pin even a settled task while a run still uses it, so in-flight duplicates
            # cannot consume its follow-up before the original batch returns.
            if work is None or (
                not work.users
                and work.task.done()
                and work.attempts < _MAX_ATTEMPTS
                and self._receipts((work,), cached)[work]["status"] == "unknown"
                # Save the follow-up if an unchanged dependency still blocks verification.
                and (
                    work.task.cancelled()
                    or all(
                        current is not previous or cached[previous]["status"] == "verified"
                        for current, previous in zip(parents, work.parents, strict=True)
                    )
                )
            ):
                task = asyncio.create_task(self._ask(specs[qid], parents))
                work = self._work[qid] = _Work(
                    qid, parents, task, 1 if work is None else work.attempts + 1
                )
            work.users += 1
            selected[qid] = work

        try:
            await asyncio.wait([work.task for work in selected.values()])
            by_work = self._receipts(selected.values())
            receipts = [by_work[selected[qid]] for qid in specs]
            return {
                "ready": not self._stopped and all(r["status"] == "verified" for r in receipts),
                "receipts": receipts,
            }
        finally:
            pending = []
            for work in selected.values():
                work.users -= 1
                if not work.users and not work.task.done():
                    if not work.task.cancelling():
                        work.task.cancel()
                    pending.append(work.task)
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)

    def settled(self) -> list[dict[str, Any]]:
        """Reconcile all receipts, including conflicts found by a later, narrower follow-up."""
        if self._stopped or not self._work or any(not w.task.done() for w in self._work.values()):
            return []
        results = self._receipts(self._work.values())
        return [results[w] for w in self._work.values()]

    async def _ask(self, spec: _Question, parents: tuple[_Work, ...]) -> dict[str, Any]:
        if parents:
            await asyncio.wait([parent.task for parent in parents])
        by_work = self._receipts(parents)
        dependencies = [by_work[parent] for parent in parents]
        try:
            if self._investigate is None:
                from .detail_seat import investigate
                from .detail_query import DetailQuery

                if self._queries is None:
                    self._queries = DetailQuery(
                        self._main.project, self._main.manager.protected_tool_paths()
                    )
                result = await investigate(
                    self._main, spec.level, spec.payload(), dependencies, queries=self._queries
                )
            else:
                result = await self._investigate(
                    self._main, spec.level, spec.payload(), dependencies
                )
            receipt = _normalize(spec.id, result)
        except Exception as error:
            receipt = _unknown(spec.id, f"Detail investigation failed ({type(error).__name__}).")
        task = asyncio.current_task()
        if self._stopped or (task is not None and task.cancelling()):
            raise asyncio.CancelledError

        for fact in receipt["facts"]:
            location = (fact["path"], fact["line"])
            self._locations.setdefault(spec.id, set()).add(location)
            excerpt = fact["fact"]
            if self._evidence.setdefault(location, excerpt) != excerpt:
                self._evidence[location] = None
        return receipt

    def _receipts(
        self, work: Iterable[_Work], by_work: dict[_Work, dict[str, Any]] | None = None
    ) -> dict[_Work, dict[str, Any]]:
        # Recheck settled receipts against conflicts discovered anywhere in the turn.
        # Iterative post-order keeps large dependency chains off the Python call stack.
        if by_work is None:
            by_work = {}
        stack = list(work)
        while stack:
            item = stack[-1]
            if item in by_work:
                stack.pop()
                continue
            if item.task.cancelled():
                # A cancelled waiter can settle while its shared dependencies still run.
                by_work[item] = _unknown(item.id, "Detail investigation was cancelled.")
                stack.pop()
                continue
            missing = [parent for parent in item.parents if parent not in by_work]
            if missing:
                stack.extend(missing)
                continue
            stack.pop()
            receipt = deepcopy(item.task.result())
            conflicts = {
                loc for loc in self._locations.get(item.id, ()) if self._evidence[loc] is None
            }
            receipt["facts"] = [
                fact for fact in receipt["facts"] if (fact["path"], fact["line"]) not in conflicts
            ]
            receipt["unknown"].extend(
                f"Conflicting evidence at {p}:{n}." for p, n in sorted(conflicts)
            )
            receipt["unknown"].extend(
                f"Dependency {parent.id} is not verified."
                for parent in item.parents
                if by_work[parent]["status"] != "verified"
            )
            if receipt["unknown"]:
                receipt["status"] = "unknown"
            by_work[item] = receipt
        return by_work
