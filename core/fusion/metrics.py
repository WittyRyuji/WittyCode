# --------------------------------------------------------------------------
# Info      :   Task-local Fusion counts and the turn-owned measurements that feed them.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-19
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Task-local Fusion counts and the turn-owned measurements that feed them.

Task-local Fusion counts (design 10 and 13.4), without persistence or tuning.

Turn-owned usage and planning receipts independent of the desktop and task registry.
"""

from __future__ import annotations

import asyncio
import math
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, fields
from typing import Any
import time
import uuid
from core.session.token_count import Tokens


RETAINED_TASKS = 200
_DESTINATIONS = ("", "self", "coder", "split")
_SCORES = ("-1", "0", "1")


@dataclass(slots=True)
class Usage:
    """Sum each token field across runs; ``unknown`` counts missing totals."""

    runs: int = 0
    tokens: int | None = 0
    seconds: float = 0.0
    first_request_tokens: int | None = None
    unknown: int = 0


@dataclass(slots=True)
class TaskMetrics:
    destination: str = ""
    experts: dict[str, Usage] = field(default_factory=dict)
    main: Usage = field(default_factory=Usage)
    runner_first_pass: bool | None = None
    sampler_blocking: bool | None = None
    misroutes: int = 0
    observer_reports: int = 0
    observer_wrong: int = 0
    compactions: int = 0
    drive: dict[str, int] = field(default_factory=dict)
    accepted: bool | None = None


def _count(value: Any) -> bool:
    return type(value) is int and value >= 0


def _seconds(value: Any) -> bool:
    try:
        return type(value) in (int, float) and value >= 0 and math.isfinite(value)
    except OverflowError:
        return False


def _boolean(value: Any) -> bool:
    if type(value) is not bool:
        raise ValueError("Expected a boolean result.")
    return value


def _drive_counts(counts: Mapping[str, int]) -> dict[str, int]:
    if not isinstance(counts, Mapping) or any(
        type(key) is not str or not _count(value) for key, value in counts.items()
    ):
        raise ValueError("Drive counters must map names to nonnegative integers.")
    return dict(counts)


def _total_tokens(left: int | None, right: int | None) -> int | None:
    return None if left is None or right is None else left + right


def _add_run(usage: Usage, tokens: int | None, seconds: float, first: int | None = None) -> None:
    if (
        (tokens is not None and not _count(tokens))
        or (first is not None and not _count(first))
        or not _seconds(seconds)
        or not _seconds(usage.seconds + seconds)
    ):
        raise ValueError(
            "Usage requires nonnegative token counts or None and finite elapsed seconds."
        )
    usage.first_request_tokens = (
        _total_tokens(usage.first_request_tokens, first) if usage.runs else first
    )
    usage.runs += 1
    usage.tokens = _total_tokens(usage.tokens, tokens)
    usage.seconds += seconds
    usage.unknown += tokens is None


def drive_counts(before: Mapping, after: Mapping) -> dict[str, int]:
    """Project counters are cumulative; remove neutral defaults from the explicit rating shares."""
    counts = {
        name: max(0, after[key] - before.get(key, 0))
        for name, key in (
            ("shared_hits", "shared_hits"),
            ("unrated", "unrated"),
            ("out_of_use", "expired"),
            ("above_qk", "above_qk"),
        )
    }
    for score in (-1, 0, 1):
        difference = after["ratings"][score] - before.get("ratings", {}).get(score, 0)
        counts[f"rating_{score}"] = max(0, difference - (counts["unrated"] if score == 0 else 0))
    return counts


class Recorder:
    """Accumulate one user turn at a time; the caller persists the result."""

    def __init__(self) -> None:
        self._id = ""
        self._task: TaskMetrics | None = None

    def _current(self) -> TaskMetrics:
        if self._task is None:
            raise ValueError("Begin a metrics task first.")
        return self._task

    def begin(self, task_id: str) -> None:
        if self._task is not None:
            raise ValueError("Finish the current metrics task first.")
        if not isinstance(task_id, str) or not task_id.strip():
            raise ValueError("A task ID is required.")
        self._id, self._task = task_id, TaskMetrics()

    def route(self, destination: str) -> None:
        task = self._current()
        if destination not in _DESTINATIONS:
            raise ValueError("Use an empty destination or self, coder or split.")
        task.destination = destination

    def expert(
        self,
        identity: str,
        *,
        tokens: int | None,
        seconds: float,
        first_request_tokens: int | None = None,
    ) -> None:
        task = self._current()
        if not isinstance(identity, str) or not identity.strip():
            raise ValueError("An expert identity is required.")
        usage = task.experts.get(identity, Usage())
        _add_run(usage, tokens, seconds, first_request_tokens)
        task.experts[identity] = usage

    def main(self, tokens: int | None, seconds: float) -> None:
        _add_run(self._current().main, tokens, seconds)

    def runner(self, passed: bool) -> None:
        task = self._current()
        passed = _boolean(passed)
        if task.runner_first_pass is None:
            task.runner_first_pass = passed

    def sampler(self, blocking: bool) -> None:
        task = self._current()
        blocking = _boolean(blocking)
        task.sampler_blocking = bool(task.sampler_blocking or blocking)

    def misroute(self) -> None:
        self._current().misroutes += 1

    def observer(self, wrong: bool = False) -> None:
        """Count one report; only an adjudicated judgement can be wrong."""
        task = self._current()
        wrong = _boolean(wrong)
        task.observer_reports += 1
        task.observer_wrong += wrong

    def compaction(self) -> None:
        self._current().compactions += 1

    def drive(self, counts: Mapping[str, int]) -> None:
        """Add task-local deltas, not project-wide snapshots.

        Use shared_hits, out_of_use, above_qk, rating_-1, rating_0, rating_1 and unrated.
        """
        task = self._current()
        for key, value in _drive_counts(counts).items():
            task.drive[key] = task.drive.get(key, 0) + value

    def accept(self, ok: bool) -> None:
        task = self._current()
        task.accepted = _boolean(ok)

    def finish(self) -> dict:
        """Close the task and return an independent JSON-ready snapshot."""
        raw = asdict(self._current())
        raw["task_id"] = self._id
        self._task, self._id = None, ""
        return raw


def _columns(raw: Any, schema: type) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise ValueError("Expected a metrics object.")
    return {part.name: raw[part.name] for part in fields(schema)}


def _load_usage(raw: Any) -> Usage:
    usage = Usage(**_columns(raw, Usage))
    if (
        not _count(usage.runs)
        or not _count(usage.unknown)
        or usage.unknown > usage.runs
        or (usage.unknown > 0) != (usage.tokens is None)
        or (usage.tokens is not None and not _count(usage.tokens))
        or (usage.first_request_tokens is not None and not _count(usage.first_request_tokens))
        or not _seconds(usage.seconds)
    ):
        raise ValueError("Invalid saved usage.")
    if not usage.runs and (usage.tokens or usage.seconds or usage.first_request_tokens is not None):
        raise ValueError("Usage totals require at least one run.")
    return usage


def load(raw: Any) -> TaskMetrics | None:
    """Read a finished snapshot; missing or invalid measurements are not zeros."""
    try:
        task = TaskMetrics(**_columns(raw, TaskMetrics))
        if task.destination not in _DESTINATIONS or not isinstance(task.experts, Mapping):
            return None
        if any(type(identity) is not str or not identity.strip() for identity in task.experts):
            return None
        if any(
            value is not None and type(value) is not bool
            for value in (task.runner_first_pass, task.sampler_blocking, task.accepted)
        ):
            return None
        if not all(
            map(
                _count,
                (task.misroutes, task.observer_reports, task.observer_wrong, task.compactions),
            )
        ):
            return None
        if task.observer_wrong > task.observer_reports:
            return None
        task.experts = {identity: _load_usage(usage) for identity, usage in task.experts.items()}
        task.main = _load_usage(task.main)
        task.drive = _drive_counts(task.drive)
        return task
    except (KeyError, TypeError, ValueError):
        return None


def retained_tasks(raw: Any) -> list[dict]:
    """Ignore malformed observations without making a conversation impossible to open."""
    entries = []
    for item in raw[-RETAINED_TASKS:] if isinstance(raw, list) else ():
        if (task := load(item)) is not None:
            ident = item.get("task_id")
            if isinstance(ident, str) and 0 < len(ident) <= 128:
                entries.append({**asdict(task), "task_id": ident})
    return entries


_UNIT_GROUP = {
    "resolve": "planning",
    "facts": "planning",
    "proposal": "planning",
    "worker": "execution",
    "runner": "review",
    "review": "review",
    "repair": "alignment",
    "finding": "alignment",
    "diagnosis": "exception",
    "supplement": "exception",
    "resume": "exception",
}
_TOKEN_PARTS = (
    "input",
    "output",
    "cacheRead",
)  # Same disjoint counters as Tokens.to_json(), not prompt sizes.


def unit_attempt_kind(stage, prior_pause):
    if prior_pause == "repair":
        return "repair"
    if prior_pause == "missing evidence":
        return "supplement"
    return "resume" if prior_pause else stage


def frozen_summary(plans: Mapping) -> dict:
    """Fold committed events, never mutate them. A diagnostic/freeze has no model cost of its own.

    Generation accounts for identifiable *bound* planning requests only, not Main's turn, debate,
    or an estimate of the prose length. A guarded native prompt supplies at most one metering record.
    Unmetered legacy attempts remain events; their old total cannot reconstruct a component split.
    """
    groups = {
        name: {
            "events": 0,
            "kinds": {},
            "calls": 0,
            "unknownUsageEvents": 0,
            "tokens": dict.fromkeys(_TOKEN_PARTS, 0),
            "knownTokens": dict.fromkeys(_TOKEN_PARTS, 0),
        }
        for name in ("planning", "exception", "alignment", "review", "execution")
    }
    zero = {"calls": 0, "usage": dict.fromkeys(_TOKEN_PARTS, 0)}

    def add(kind, meter=None):
        group = groups[_UNIT_GROUP[kind]]
        group["events"] += 1
        group["kinds"][kind] = group["kinds"].get(kind, 0) + 1
        meter = meter if isinstance(meter, Mapping) else {}
        calls, usage = meter.get("calls"), meter.get("usage")
        group["calls"] = _total_tokens(group["calls"], calls if _count(calls) else None)
        unknown = False
        known = meter.get("knownUsage", usage)
        for part in _TOKEN_PARTS:
            n = usage.get(part) if isinstance(usage, Mapping) else None
            subtotal = known.get(part) if isinstance(known, Mapping) else None
            if _count(subtotal):
                group["knownTokens"][part] += subtotal
            if not _count(n):
                n, unknown = None, True
            group["tokens"][part] = _total_tokens(group["tokens"][part], n)
        group["unknownUsageEvents"] += int(unknown)

    units = 0
    for plan in plans.values():
        add("resolve", zero)
        planning = plan.get("planningUsage")
        planning = planning if isinstance(planning, Mapping) else {}
        add("facts", planning.get("facts"))
        if "proposal" in planning:
            add("proposal", planning["proposal"])
        for case in plan["cases"].values():
            units += 1
            prior, last_handoff = "", None
            for h in case.get("history", ()):
                kind = h.get("meterKind")
                if not isinstance(kind, str) or kind not in _UNIT_GROUP:
                    kind = unit_attempt_kind(h["stage"], prior)
                add(kind, h.get("meter"))
                prior = h.get("reason", "")
                if isinstance(h.get("handoff"), Mapping):
                    last_handoff = h["handoff"]
                    add("finding" if last_handoff.get("diagnostic") == "U03" else "diagnosis", zero)
            # An undispatched refusal has no attempt row. Otherwise the cursor mirrors the last handoff.
            if isinstance(case.get("handoff"), Mapping) and case["handoff"] != last_handoff:
                add("diagnosis", zero)
    return {"plans": len(plans), "units": units, "groups": groups}


def summary(tasks: Sequence[Mapping]) -> dict:
    """Cost of all valid tasks per accepted task, with small-task costs broken out.

    Failed attempts still cost time and tokens. First-pass rate uses tasks with
    Runner results; rating shares exclude unrated records.
    """
    destinations = dict.fromkeys(_DESTINATIONS, 0)
    costs = {destination: Usage() for destination in _DESTINATIONS}
    total = Usage()
    ratings = dict.fromkeys(_SCORES, 0)
    accepted = runner_seen = runner_passed = misroutes = wrong = expert_runs = unrated = 0
    for raw in tasks:
        task = load(raw)
        if task is None:
            continue
        destinations[task.destination] += 1
        accepted += task.accepted is True
        runner_seen += task.runner_first_pass is not None
        runner_passed += task.runner_first_pass is True
        misroutes += task.misroutes
        wrong += task.observer_wrong
        expert_runs += sum(usage.runs for usage in task.experts.values())
        unrated += task.drive.get("unrated", 0)
        for score in ratings:
            ratings[score] += task.drive.get(f"rating_{score}", 0)
        for usage in (task.main, *task.experts.values()):
            for cost in (total, costs[task.destination]):
                cost.tokens = _total_tokens(cost.tokens, usage.tokens)
                cost.seconds += usage.seconds
    rated = sum(ratings.values())
    return {
        "tasks": sum(destinations.values()),
        "accepted": accepted,
        "tokens_per_accepted": (None if total.tokens is None else total.tokens / accepted)
        if accepted
        else 0.0,
        "seconds_per_accepted": total.seconds / accepted if accepted else 0.0,
        "destinations": destinations,
        "unrouted": {"tokens": costs[""].tokens, "seconds": costs[""].seconds},
        "self": {"tokens": costs["self"].tokens, "seconds": costs["self"].seconds},
        "runner_first_pass_rate": runner_passed / runner_seen if runner_seen else 0.0,
        "misroutes": misroutes,
        "observer_false_report_rate": wrong / expert_runs if expert_runs else 0.0,
        "rating_shares": {
            score: count / rated if rated else 0.0 for score, count in ratings.items()
        },
        "unrated": unrated,
    }


@dataclass(slots=True)
class MeasuredUsage:
    before: Tokens | None
    started: float = field(default_factory=time.monotonic)
    seen: bool = False
    unknown: bool = False
    first_input: int | None = None
    calls: int = 0
    summary_calls: int = 0
    summary_unknown: bool = False

    def request(self, known: bool, first_input: int | None) -> None:
        self.calls += 1
        if not self.seen:
            self.first_input = first_input
        self.seen = True
        self.unknown |= not known

    def total(self, after: Tokens | None) -> int | None:
        if self.unknown or self.summary_unknown or after is None:
            return None
        delta = after if self.before is None else after.since(self.before)
        return delta.total if delta is not None else None

    def unit_meter(self, after: Tokens | None, started: bool) -> dict:
        calls = self.calls + self.summary_calls
        if not calls:
            # A sent turn without its terminal observation may have spent tokens. A preflight refusal did not.
            return {
                "calls": None if started else 0,
                "usage": None if started else Tokens().to_json(),
            }
        delta = (
            after
            if self.before is None
            else after.since(self.before)
            if after is not None
            else None
        )
        known = delta.to_json() if delta is not None else None
        if self.unknown or self.summary_unknown:
            return {"calls": calls, "usage": None, "knownUsage": known}
        return {"calls": calls, "usage": known}


@dataclass(slots=True)
class TaskMeasurement:
    owner: object
    session: str
    main: MeasuredUsage
    recorder: Recorder = field(default_factory=Recorder)
    experts: dict[str, MeasuredUsage] = field(default_factory=dict)
    drive_before: dict | None = None
    planning_reply: tuple[str, dict] | None = (
        None  # Only the last isolated tool-producing Main request.
    )


class TurnMetrics:
    def __init__(
        self,
        *,
        drive_enabled: Callable[[], bool] = lambda: False,
        drive_stats: Callable[[], dict] | None = None,
        retain: Callable[[dict], None] | None = None,
    ) -> None:
        self.active: TaskMeasurement | None = None
        self._drive_enabled, self._drive_stats, self._retain = drive_enabled, drive_stats, retain

    async def sample(self, owner: object, *, start: bool = False) -> None:
        task = self.active
        if (
            task is None
            or task.owner is not owner
            or self._drive_stats is None
            or not self._drive_enabled()
            or (not start and task.drive_before is None)
        ):
            return
        from core.fusion.drive.store import DriveError

        try:
            stats = await asyncio.wait_for(asyncio.to_thread(self._drive_stats), timeout=1.0)
        except (DriveError, OSError, sqlite3.Error, ValueError, TimeoutError):
            return  # Telemetry is best effort, never a tool or turn failure.
        if self.active is task:
            if start:
                task.drive_before = stats
            elif stats:
                task.recorder.drive(drive_counts(task.drive_before or {}, stats))

    def settle(self, owner: object, usage: Tokens | None) -> None:
        if (record := self.finish(owner, usage)) is not None and self._retain is not None:
            self._retain(record)

    def begin(self, owner: object, session: str, baseline: Tokens | None) -> None:
        task = TaskMeasurement(owner, session, MeasuredUsage(baseline))
        task.recorder.begin(uuid.uuid4().hex)
        self.active = task

    def finish(self, owner: object, usage: Tokens | None) -> dict | None:
        task = self.active
        if task is None or task.owner is not owner:
            return None
        self.active = None
        task.recorder.main(task.main.total(usage), time.monotonic() - task.main.started)
        return task.recorder.finish()

    def exclude_side_usage(self, tokens: Tokens) -> None:
        if self.active is not None:
            main = self.active.main
            main.before = (main.before or Tokens()).plus(tokens)

    def route(self, destination: str) -> None:
        if self.active is not None:
            self.active.recorder.route(destination)

    def accept(self, ok: bool) -> None:
        if self.active is not None:
            self.active.recorder.accept(ok)

    def request(self, session: str, known: bool, first_input: int | None = None) -> None:
        task = self.active
        if task is not None:
            run = task.main if session == task.session else task.experts.get(session)
            if run is not None:
                run.request(known, first_input)

    def summary_request(self, session: str, known: bool) -> None:
        task = self.active
        if task is None:
            return
        run = task.main if session == task.session else task.experts.get(session)
        if run is not None:
            run.summary_calls += 1
            run.summary_unknown |= not known

    def compaction(self, session: str) -> None:
        task = self.active
        if task is not None and (session == task.session or session in task.experts):
            task.recorder.compaction()

    def planning_reply(self, calls: Sequence[str], mixed: bool, usage: Tokens | None) -> None:
        task = self.active
        if task is not None:
            task.planning_reply = None
            if len(calls) == 1 and calls[0] in ("submit_work_plan", "submit_plan"):
                task.planning_reply = (
                    calls[0],
                    {
                        "calls": 1,
                        "usage": usage.to_json() if usage is not None and not mixed else None,
                    },
                )

    def take_planning_reply(self, name: str) -> dict:
        task = self.active
        if task and task.planning_reply and task.planning_reply[0] == name:
            _, meter = task.planning_reply
            task.planning_reply = None
            return meter
        return {
            "calls": None,
            "usage": None,
        }  # Mixed tool batch or a native prompt without a per-response bill.
