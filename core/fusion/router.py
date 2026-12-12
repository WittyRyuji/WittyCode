# --------------------------------------------------------------------------
# Info      :   Route Fusion work to seats and bind the Main turn's topic declarations.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-22
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Route Fusion work to seats and bind the Main turn's topic declarations.

The V3 tiering curve deciding which seat a work item's score dispatches to.

Two rational thresholds bound the score band of the worker seat (L2): at or
below the low threshold the light seat (L3) takes the item, at or above the
high threshold the main seat (L1) does. Both thresholds slide with the
difficulty index ``N`` (0-100) along a smoothstep-shaped rational curve
pinned at its declared high, midpoint and low anchors, so gate positions are
stable, reproducible and comparable exactly. All arithmetic is ``Fraction``;
scores are decimals in ``0..1`` and boundary scores keep their declared seat.

Frozen work-item allocations: which of the three policy seats a workstream dispatches to.

A route declares items once; the registry then keeps them frozen for the rest of the session.
``seal`` normalizes one item into its stored record and recomputes its seat from (N, score)
with :func:`dispatch.tier`, so a stored or re-submitted allocation can never disagree with
its inputs — re-scoring or renaming is refused at freeze time and a tampered record at load
time. Pure helpers: no I/O and no knowledge of the registry or the models themselves.

Only an active Fusion Main can bind an execution declaration to a turn.

Bind optional debate and progress publication to the same active Main turn.
"""

from __future__ import annotations

import math
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from collections.abc import Callable, Mapping, Sequence
from typing import Any
from core.fusion.catalog.identity import WORK_ITEM_ROLES
import asyncio
from core.harness.command_call import Outcome
from core.session.turn.record import Turn
from core.fusion.recovery import ResumeTarget
import uuid
from core.provider.openai.errors import ChatGPTError
from core.session.record.saved import SavedTurn


_LOW_ANCHORS = (Fraction(910, 1000), Fraction(300, 1000), Fraction(190, 1000))
_HIGH_ANCHORS = (Fraction(950, 1000), Fraction(850, 1000), Fraction(275, 1000))
"""(H, M, L) anchors of the L3->L2 and L2->L1 threshold curves."""


def check_index(N: object) -> int:
    """The difficulty index is a real ``int`` in ``0..100`` — never a bool, float or NaN."""
    if isinstance(N, bool) or not isinstance(N, int):
        raise ValueError("The difficulty index N must be an integer in 0..100.")
    if not 0 <= N <= 100:
        raise ValueError("The difficulty index N must be an integer in 0..100.")
    return N


_SCORE_DIGITS = 30
"""A score may carry at most 30 significant digits and a 30-shift decimal exponent; anything wilder is refused
before it can construct a giant ``Fraction`` or a huge ``Decimal`` mantissa."""
_MAX_SCORE_BITS = 160
"""A supplied ``Fraction``'s numerator/denominator bit bound; the exact decimals above need far less."""


def _bounded_decimal(value: Decimal) -> Decimal:
    if (
        not value.is_finite()
        or len(value.as_tuple().digits) > _SCORE_DIGITS
        or abs(value.adjusted()) > _SCORE_DIGITS
    ):
        raise ValueError("The score must be a finite decimal in 0..1.")
    return value


def check_score(value: object) -> Fraction:
    """One decimal score in ``0..1``, converted exactly; bool and non-finite values are refused."""
    score: Fraction
    if isinstance(value, bool):
        raise ValueError("The score must be a decimal in 0..1.")
    if isinstance(value, Fraction):
        score = value
    elif isinstance(value, int):
        score = Fraction(value)
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("The score must be a finite decimal in 0..1.")
        score = Fraction(str(value))
    elif isinstance(value, Decimal):
        score = Fraction(_bounded_decimal(value))
    elif isinstance(value, str):
        try:
            parsed = Decimal(value)
        except InvalidOperation:
            raise ValueError("The score must be a decimal in 0..1.") from None
        score = Fraction(_bounded_decimal(parsed))
    else:
        raise ValueError("The score must be a decimal in 0..1.")
    if (
        score.denominator.bit_length() > _MAX_SCORE_BITS
        or score.numerator.bit_length() > _MAX_SCORE_BITS
    ):
        raise ValueError("The score must be a decimal in 0..1.")
    if not 0 <= score <= 1:
        raise ValueError("The score must be a decimal in 0..1.")
    return score


def _threshold(anchors: tuple[Fraction, Fraction, Fraction], N: int) -> Fraction:
    """The exact threshold at index ``N``, decreasing strictly from ``H`` to ``L``.

    ``x = N/100``; ``u = x²(3−2x)``; ``r = (H−M)/(M−L)``;
    ``T = L + (H−L)(1−u)/(1−u+ru)`` passes through ``M`` at ``u = 1/2``.
    """
    high, mid, low = anchors
    x = Fraction(N, 100)
    u = x * x * (3 - 2 * x)
    r = (high - mid) / (mid - low)
    return low + (high - low) * (1 - u) / (1 - u + r * u)


def thresholds(N: int) -> tuple[Fraction, Fraction]:
    """The ``(low, high)`` gates at index ``N``: at or under ``low`` goes L3, at or over ``high`` goes L1."""
    N = check_index(N)
    return _threshold(_LOW_ANCHORS, N), _threshold(_HIGH_ANCHORS, N)


def tier(N: int, score: object) -> str:
    """The seat one scored work item dispatches to: ``"L3"``, ``"L2"`` or ``"L1"``.

    Boundary scores keep the declared seat: equal to the low gate is L3, equal
    to the high gate is L1; anything strictly between them is L2.
    """
    low, high = thresholds(N)
    value = check_score(score)
    if value <= low:
        return "L3"
    if value >= high:
        return "L1"
    return "L2"


SEAT_ROLE = {"L1": "main", "L2": "worker", "L3": "light"}
"""Which policy reasoning level a seat uses."""
_ROLES = ("worker", "light")
_ITEM_KEYS = frozenset(
    ("id", "workstream", "role", "score", "reason", "paths", "deps", "acceptance")
)
_MAX_ID = 64
_MAX_DEPS = 16
_MAX_PATHS = 128


def key(workstream: str, role: str) -> tuple[str, str]:
    """The binding key: same workstream and expert role share one frozen allocation."""
    return workstream.strip().casefold(), role


def _text(value: Any, field_name: str, limit: int, *, required: bool = True) -> str:
    if (
        not isinstance(value, str)
        or (required and not value.strip())
        or len(value) > limit
        or any(ord(c) < 32 for c in value)
    ):
        raise ValueError(f"A work item needs a valid {field_name}.")
    return value.strip()


def _paths(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if (
        not isinstance(value, (list, tuple))
        or len(value) > _MAX_PATHS
        or any(
            not isinstance(path, str) or not path.strip() or any(c in path for c in "*?\0")
            for path in value
        )
    ):
        raise ValueError("A work item's paths must be a list of concrete project-relative paths.")
    return tuple(dict.fromkeys(path.strip().replace("\\", "/") for path in value))


def _deps(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if (
        not isinstance(value, (list, tuple))
        or len(value) > _MAX_DEPS
        or any(not isinstance(dep, str) or not dep.strip() or len(dep) > _MAX_ID for dep in value)
    ):
        raise ValueError("A work item's deps must be a short list of other item ids.")
    return tuple(dep.strip() for dep in value)


def _decimal(value: Any) -> Decimal:
    """The score as an exact finite ``Decimal`` for storage; a non-terminating Fraction is refused."""
    score = check_score(value)
    text = format(Decimal(score.numerator) / Decimal(score.denominator), "f")
    if check_score(text) != score:
        raise ValueError("A work item's score must be an exact decimal in 0..1.")
    return Decimal(text)


def seal(raw: Mapping[str, Any], N: object, *, from_route: bool = False) -> dict[str, Any]:
    """Validate an allocation under the session's preference, reporting all invalid fields together.

    ``N`` comes from the runtime, not the route. Stored ``N`` and ``seat`` must match the recomputed values.
    """
    if not isinstance(raw, Mapping):
        raise ValueError("A work item must be an object.")
    problems: list[str] = []

    def checked(validate: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        try:
            return validate(*args, **kwargs)
        except ValueError as error:
            problems.append(str(error))
            return None

    unknown = set(raw) - (_ITEM_KEYS | {"N", "seat", "new_facts"})
    score_alias = bool(unknown & {"n", "n_i", "difficulty"})
    if unknown:
        problems.append(f"Unknown work item fields: {', '.join(sorted(map(str, unknown)))}.")
    if score_alias:
        problems.append("Use score (decimal in 0..1) for difficulty; omit the aliases.")
    if raw.get("score") is None and not score_alias:
        problems.append("A work item needs a decimal score in 0..1.")
    score = checked(_decimal, raw["score"]) if raw.get("score") is not None else None
    role = raw.get("role")
    if role not in _ROLES:
        problems.append(f"Set role to {WORK_ITEM_ROLES}.")
    index = checked(check_index, N)
    if "N" in raw and (from_route or (index is not None and raw["N"] != index)):
        problems.append("Omit N: it is fixed by the session preference, not by the brief.")
    record = {
        "id": checked(_text, raw.get("id"), "id", _MAX_ID),
        "workstream": checked(_text, raw.get("workstream"), "workstream", 160),
        "role": role,
        "N": index,
        "score": format(score, "f") if score is not None else None,
        "reason": checked(_text, raw.get("reason"), "reason", 4000),
        "paths": checked(_paths, raw.get("paths")),
        "deps": checked(_deps, raw.get("deps")),
        "acceptance": checked(
            _text, raw.get("acceptance", ""), "acceptance", 50_000, required=False
        ),
    }
    if index is not None and score is not None:
        record["seat"] = tier(index, check_score(record["score"]))
        if "seat" in raw and raw["seat"] != record["seat"]:
            problems.append("A stored work item seat does not match its N and score.")
    if raw.get("new_facts") is not None:
        record["new_facts"] = checked(_text, raw["new_facts"], "new_facts", 4000)
    if problems:
        raise ValueError(" ".join(problems))
    return record


def _score_of(record: Mapping[str, Any]):
    return check_score(record.get("score"))


def same(frozen: Mapping[str, Any], candidate: Mapping[str, Any]) -> bool:
    """Two allocations match when every model-supplied field agrees; score compares exactly, not textually.
    ``N``, ``seat`` and ``new_facts`` are runtime-derived or request-only and never part of the comparison,
    so an identical item re-sealed under a moved preference still matches its frozen record."""
    if not isinstance(candidate, Mapping):
        return False
    try:
        other = seal(
            {name: candidate[name] for name in _ITEM_KEYS if name in candidate}, frozen["N"]
        )
    except ValueError:
        return False
    fields = _ITEM_KEYS - {"score"}
    return all(frozen.get(field) == other[field] for field in fields) and _score_of(
        frozen
    ) == _score_of(other)


def reestimate(frozen: Mapping[str, Any], candidate: Mapping[str, Any]) -> bool:
    """``candidate`` only re-estimates ``frozen`` when every field but ``score`` and ``reason`` is unchanged:
    a new-facts update may move the estimate, never the item's identity, write scope or dependencies."""
    fields = _ITEM_KEYS - {"score", "reason"}
    return all(frozen.get(field) == candidate.get(field) for field in fields)


def covers(record: Mapping[str, Any], given: Sequence[str]) -> bool:
    """Delegated write paths must stay inside the frozen ones. An empty frozen list claims none, and a
    delegation that declares no paths reserves the project — inside nothing that was frozen."""
    frozen = record.get("paths") or ()
    if not given or not frozen:
        return False
    return all(
        any(given_path == path or given_path.startswith(path + "/") for path in frozen)
        for given_path in given
    )


def check_deps(records: Sequence[Mapping[str, Any]]) -> str:
    """Deps must point at items frozen in the same session and form no cycles, including across prior freezes."""
    known = {record["id"] for record in records}
    for record in records:
        dangling = [dep for dep in record["deps"] if dep not in known]
        if dangling:
            return f"Work item {record['id']!r} depends on unknown ids: {', '.join(dangling)}."
        if record["id"] in record["deps"]:
            return f"Work item {record['id']!r} depends on itself."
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
                    return "Work item dependencies form a cycle."
                visiting.add(dep)
                stack.append((dep, iter(deps.get(dep, ()))))
                break
            else:
                stack.pop()
                visiting.discard(node)
                done.add(node)
    return ""


def _initial(
    turn: Turn,
    *,
    target: ResumeTarget | None,
    approved: bool,
) -> dict[str, Any] | None:
    """A manual continuation identifies the original simple task, not an expert execution grant."""

    if target is not None:
        return {
            "turn": turn,
            "kind": target.kind,
            "intent": "execute",
            "task_id": target.task,
            "resume_source": "manual",
            "outcome": Outcome(
                f"Continue the original {target.kind} task; the declaration is already bound."
            ),
        }
    if not approved:
        return None
    return {
        "turn": turn,
        "kind": "complex",
        "intent": "discussion",
        "approved": True,
        "outcome": Outcome(
            "No validated work plan is bound to this approval; answer the user; this turn cannot execute."
        ),
    }


class TurnDeclaration:
    """One intent and one in-flight review per Main turn. A late answer cannot unlock its successor."""

    def __init__(self):
        self._turn = self._receipt = None

    def begin(self, turn, *, target=None, approved=False):
        self._turn = turn
        self._receipt = _initial(turn, target=target, approved=approved)

    def state(self, turn):
        return self._receipt if self._turn is turn else None

    async def declare(self, turn, kind, intent, *, route, opened, commit, current):
        def valid():
            return turn is not None and self._turn is turn and current()

        if not valid():
            return Outcome("The Main turn changed before declaration.", True)
        if self._receipt is not None:
            if task := self._receipt.get("task"):
                return await asyncio.shield(task)
            return self._receipt["outcome"]

        async def review():
            try:
                outcome = await route()
            except Exception as error:
                outcome = Outcome(f"Declare failed: {type(error).__name__}.", True)
            if not valid():
                return Outcome("The Main turn changed during declaration.", True)
            receipt = {
                "turn": turn,
                "kind": kind,
                "intent": intent,
                "failed": outcome.is_error,
                "outcome": outcome,
            }
            self._receipt = receipt
            return commit(receipt)

        task = asyncio.create_task(review())
        self._receipt = {"turn": turn, "task": task}
        try:
            opened()
            return await task
        finally:
            if not task.done():
                task.cancel()


async def declare(
    main, runtime, kind, intent, topic, next_step="", discussion=None, discussion_reason=""
):
    from core.fusion.debate_bridge import discussion_choice

    turn = main._turn
    enabled, reason = discussion_choice(turn, kind, discussion, discussion_reason)

    def commit(receipt):
        receipt.update(topic=topic, discussion=enabled, discussion_reason=reason)
        outcome = _commit(main, receipt)
        if not outcome.is_error:
            receipt["phase"] = "get_detail"
        return outcome

    return await runtime.declarations.declare(
        turn,
        kind or "complex",  # Legacy execution guard; never derive it from the discussion decision.
        intent,
        route=lambda: _route_topic(main, enabled, intent, topic, reason),
        opened=lambda: _opening(main, turn, next_step),
        commit=commit,
        current=lambda: main.active_team is runtime
        and main._turn is turn
        and not main._close_requested
        and not getattr(turn, "stopping", False),
    )


def record_cancellation(main, turn):
    record = _record(main, turn)
    if not main._close_requested and record is not None and record.fusion_task:
        turn.fusion_outcome = record.fusion_outcome = "cancelled"


def _record(main, turn: Turn | None) -> SavedTurn | None:
    if (
        main.active_team is None
        or main._fusion_identity is not None
        or turn is None
        or turn is not main._turn
        or not turn.running
        or not main.saved.turns
    ):
        return None
    record = main.saved.turns[-1]
    return record if record.start == main.slot.record.start and record.finished is None else None


def _opening(main, turn: Turn | None, text: str) -> None:
    if text and (record := _record(main, turn)) is not None and not record.opening:
        assert turn is not None
        record.opening = text
        main.transcript.set_turn_opening(turn, text)
        main.checkpoints.schedule()
        main._changed()


def _commit(main, receipt: dict) -> Outcome:
    record = _record(main, receipt["turn"])
    if (
        receipt["intent"] == "execute"
        and not receipt["outcome"].is_error
        and record is not None
        and record.start == main.slot.record.start
        and record.finished is None
    ):
        record.fusion_task = record.fusion_task or uuid.uuid4().hex
        record.fusion_kind = receipt["kind"]
        try:
            main.checkpoints.now(required=True)
        except ChatGPTError:
            record.fusion_task = record.fusion_kind = ""
            receipt.update(
                failed=True,
                outcome=Outcome("Could not save the Fusion task before dispatch.", True),
            )
    return receipt["outcome"]


async def _route_topic(main, discussion: bool, intent: str, topic: str, reason: str) -> Outcome:
    from core.fusion import debate_bridge
    from core.fusion.debate import DebateError
    from core.fusion.policy import FusionError

    if main.active_team is None:
        return Outcome("Fusion mode is not active.", True)
    if discussion:
        try:
            result = await debate_bridge.discuss(main, topic)
        except (DebateError, FusionError) as error:
            text = f"Preliminary discussion did not complete: {error}"
        else:
            text = debate_bridge.result_text(result)
    else:
        text = "Preliminary discussion skipped by choice; no discussion model was called."
    exit_guidance = {
        "discussion": "Answer the question and disclose unresolved evidence; do not create an implementation plan.",
        "plan": "Submit the plan with plan_init and stop at the plan; do not execute.",
        "execute": "Call plan_init before editing project files; implement a Complex plan through its work orders.",
    }
    return Outcome(
        f"Discussion={discussion}; intent={intent}. {reason}\n{text}\n\n"
        f"Topic: {topic}\nUse Get Detail (`get_detail`) when evidence is needed; preview is optional. "
        f"Do not present unresolved evidence as verified. {exit_guidance[intent]}"
    )


async def team_snapshot(fusion, profile_root) -> str:
    """Local model profiles of the Fusion seats, read-only, for planning and work split."""
    from core.fusion.work_order_tools import PLAN_GUIDE

    return PLAN_GUIDE + await _frontiercode_reference(fusion, profile_root)


async def _frontiercode_reference(fusion, profile_root) -> str:
    from core.fusion import cognition_benchmark, profiles
    from core.fusion.policy import FusionError

    policy = fusion.registry.policy
    seats = []
    for seat, role, models in (
        ("L1", "main", (policy.main,)),
        ("L2", "worker", policy.workers),
        ("L3", "light", policy.lights),
    ):
        for model in models:
            if cognition_benchmark.matches(model):
                try:
                    seats.append((seat, model, fusion.experts.reasoning_for(model, role)))
                except FusionError:
                    continue  # No confirmed effort; never infer one from the native model ID.
    if not seats:
        return ""
    reference = await asyncio.to_thread(profiles.frontiercode_snapshot, profile_root, seats)
    return "\n\n" + reference if reference else ""


def sections_for(runtime, tools) -> dict[str, str]:
    if runtime is None:
        return {}
    extra = {"fusion": runtime.packet.instructions()}
    if tools.known("declare_topic"):
        from core.fusion import debate_bridge

        extra["debate"] = debate_bridge.DECLARE_TOPIC_GUIDANCE
    return extra


async def expert_context(team, agent_id: str) -> Any:
    """The saved context of one bound expert instance, for a handoff or a resumed seat."""
    from core.fusion.policy import FusionError
    from core.harness.binding import BindingError, load_bound

    expert = team.registry.agents[agent_id]
    binding = expert.archive(team.owner)
    try:
        return await load_bound(
            binding,
            load=team.parent.manager.sessions.load,
            project=team.parent.project,
            current=lambda bound: team.registry.agents.get(agent_id) is expert
            and expert.archive(team.owner) == bound,
        )
    except BindingError as error:
        raise FusionError(str(error)) from error
