# --------------------------------------------------------------------------
# Info      :   Estimate and authorize V1.2 work orders from the current policy.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   The planner receives a streaming port; checking the policy never constructs a worker.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Planning, estimates and authorization behind the six work-order operations."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from itertools import zip_longest
from typing import Any

from core.fusion import review, review_seat, step_budget
from core.fusion.router import SEAT_ROLE
from core.fusion.backends import GUARDED
from core.fusion.job_store import DomainError
from core.fusion.model_selection import rank_order_pool
from core.fusion.reasoning import requested_effort
from core.harness import compact
from core.harness.planning import generation_prompt
from core.provider.inference import Shape, build_request
from core.prompt.input import user_message

PLAN_FORMAT = generation_prompt(
    'Answer with one JSON object and nothing else: {"tasks":[{"id":"a","goal":"one deliverable",'
    '"paths":["src"],"acceptance":"how it is checked","deps":[],"risk":30}]}. Use short local ids; '
    'risk is 0-100, how hard and risky the task is. The "paths" of a task are only the project files or folders it may create or change: any project file can be '
    "read, so leave out what a task only reads, and a task that only reads or checks lists none. "
    "Tasks whose paths do not overlap run at the same time. Give dependencies by local id. Do not "
    "choose models, budgets or experts."
)
DEFAULT_STEPS = 24


class RuntimeWorkPolicy:
    """Answer the protocol's planning and resource questions from the Main session's Fusion policy."""

    def __init__(
        self,
        policy,
        stream,
        *,
        offers: Callable[[str, str], dict | None] | None = None,
        eligible: Callable[[str, str], bool] = lambda *_: True,
        enabled: Callable[[str], bool] = lambda _: False,
        step_settings: Callable[[], tuple[step_budget.Side, step_budget.Side, int]] | None = None,
        checkpoint: Callable[[Mapping[str, Any]], bool] | None = None,
        admit: Callable[[int], None] = lambda _: None,
        record_request=None,
    ) -> None:
        """Read the current policy at each decision, including the final delivery fence."""

        self._policy, self._stream = policy, stream
        self._offers, self._eligible, self._enabled = offers, eligible, enabled
        self._step_settings, self._checkpoint = step_settings, checkpoint
        self._admit, self._record_request = admit, record_request

    def place(self, ordinal: int) -> tuple[str, str, str | None, str]:
        """Rank eligible candidates before freezing the binding; never reroute a frozen task."""

        policy = self._policy()
        roster = [
            (seat, model)
            for pair in zip_longest(policy.workers, policy.lights)
            for seat, model in zip(("L2", "L3"), pair)
            if model is not None
        ]
        seat, model = roster[ordinal % len(roster)]
        reason = "fixed configured order"
        if self._offers is not None and self._enabled("order_selection"):
            original = seat
            pools = {"L2": policy.workers, "L3": policy.lights}
            for candidate in (seat, "L3" if seat == "L2" else "L2"):
                pool = pools[candidate]
                pivot = pool.index(model) if candidate == original else 0
                # When profiles are missing, keep the baseline's turn through the configured pool.
                offers = [
                    offer
                    for member in (*pool[pivot:], *pool[:pivot])
                    if (offer := self._offers(member, SEAT_ROLE[candidate])) is not None
                ]
                if not offers:
                    continue
                choice = rank_order_pool(policy.preference, candidate, offers)[0]
                seat, model = candidate, choice["model"]
                reason = f"preference {policy.preference}: {choice['rank_basis']}"
                if seat != original:
                    reason = f"{original} has no eligible candidate; {reason}"
                break
            else:
                raise DomainError(409, "No configured expert is eligible for this work order")
        return seat, model, requested_effort(policy.reasoning, model, SEAT_ROLE[seat]), reason

    def checks(self, spec: Mapping[str, Any]) -> list[str]:
        """The checks a writing task gets: those Main declared, and those the cost-quality formula requires
        (``review.plan_review``: a Runner when Main says its acceptance can be run, a QualitySampler by risk and
        preference, the L1 review of a high-risk task on a quality-leaning session)."""

        if not spec.get("paths"):
            return []
        declared = set(spec.get("checks", ()))
        planned = review.plan_review(
            self._policy().preference,
            int(spec.get("risk", 0)),
            runnable="runner" in declared,
            has_current_evidence=False,
        )
        wanted = set(declared)
        if planned.runner:
            wanted.add("runner")
        if planned.sampler or planned.review:
            wanted.add("qs")
        return [kind for kind in ("runner", "qs") if kind in wanted]

    def _candidate(self, model: str, seat: str) -> review_seat.Candidate | None:
        offer = self._offers(model, SEAT_ROLE[seat]) if self._offers is not None else {}
        if offer is None:
            return None
        return review_seat.Candidate(
            model,
            seat,
            offer.get("score"),
            offer.get("cost"),
            str(offer.get("actual_model") or ""),
        )

    def review_place(
        self, author: str, author_seat: str
    ) -> tuple[str, str, str | None, str] | None:
        """The frozen seat of a check of ``author``'s delivery: another model by ``review_seat``; ``None`` when no
        configured model other than the author's can check it."""

        policy = self._policy()
        seats = [
            ("L1", policy.main),
            *(("L2", m) for m in policy.workers),
            *(("L3", m) for m in policy.lights),
        ]
        pool = [c for seat, model in seats if (c := self._candidate(model, seat)) is not None]
        writer = self._candidate(author, author_seat) or review_seat.Candidate(author, author_seat)
        choice = review_seat.choose(writer, pool, policy.preference)
        if choice is None:
            return None
        picked = choice.candidate
        reason = f"check: {choice.reason}"
        return (
            picked.seat,
            picked.model,
            requested_effort(policy.reasoning, picked.model, SEAT_ROLE[picked.seat]),
            reason,
        )

    def planner(self) -> str:
        """The first seat model this session can request directly: L1, else L2 (Devin and Factory run their own loop)."""

        policy = self._policy()
        model = next((m for m in (policy.main, *policy.workers) if not m.startswith(GUARDED)), "")
        if not model:
            raise DomainError(
                409, "Neither the L1 nor the L2 model can be requested directly to draft the plan"
            )
        return model

    async def draft(self, goal: str, constraints: Any) -> str:
        """Ask the planning seat model for a structured proposal; plan_init validates and stores it."""

        from core.fusion.backends import native_model

        page = self.planner()
        policy = self._policy()
        effort = requested_effort(
            policy.reasoning, page, "main" if page == policy.main else "worker"
        )
        model = native_model(page)
        body = "Goal:\n" + goal
        if constraints not in (None, "", {}, []):
            body += "\n\nConstraints:\n" + json.dumps(constraints, ensure_ascii=False)
        request = build_request(
            model=model,
            instructions=PLAN_FORMAT,
            items=[user_message(body)],
            tools=[],
            reasoning=effort,
            shape=Shape(
                encrypted_reasoning=False,
                reasoning_summary=None,
                parallel_tool_calls=False,
                cache_developer_instructions=False,
            ),
        )
        self._admit(compact.estimate_text(body) + compact.estimate_text(PLAN_FORMAT))
        return await compact.ask(
            self._stream,
            model,
            effort,
            "",
            [],
            request=request,
            on_request=self._record_request,
            retry=False,
        )

    def estimate(
        self, task: Mapping[str, Any], previous: Mapping[str, Any] | None, used: Mapping[str, int]
    ) -> Mapping[str, int]:
        """What is left of the policy's per-task time and token allowance after the recorded use."""

        policy = self._policy()
        steps, seconds = DEFAULT_STEPS, policy.max_seconds
        if self._step_settings is not None and (
            previous is not None or self._enabled("order_adaptive")
        ):
            low, high, cap = self._step_settings()
            spent_steps = used.get("steps", 0)
            # Global steps bound each attempt; a manual Fusion maximum bounds the whole task.
            remaining = cap if high.adaptive else max(0, min(cap, high.value - spent_steps))
            acceptance = str(task.get("acceptance", ""))
            size = step_budget.task_size(
                paths=len(set(task["paths"])), acceptance=acceptance, text=task["goal"] + acceptance
            )
            if previous is not None:
                # Re-estimate work still outstanding from the last formal checkpoint, not from a
                # model's requested allowance. Observed exhaustion adds a bounded rework factor.
                unresolved = "\n".join(previous["remaining"])
                size = step_budget.task_size(
                    paths=len(set(task["paths"])),
                    acceptance=acceptance,
                    text=unresolved + acceptance,
                )
            # (Main's 0-100 risk of the task is the curve's difficulty: up to half again as many steps)
            band = step_budget.resolve_curve04(
                low, high, size, remaining, difficulty=int(task.get("risk", 0)) / 100
            )
            steps = band.steps if remaining else 0
            if previous is not None and high.adaptive:
                steps = min(band.high, max(steps, 2 * previous["usage"].get("steps", 0)))
            if policy.max_seconds_adaptive:
                seconds = min(
                    step_budget.adaptive_seconds(steps),
                    max(0, step_budget.MAX_SECONDS - used.get("seconds", 0)),
                )
            else:
                seconds = max(0, seconds - used.get("seconds", 0))
        else:
            seconds = max(0, seconds - used.get("seconds", 0))
        tokens = max(policy.max_tokens - used.get("tokens", 0), 0) if policy.max_tokens else 0
        return {"seconds": seconds, "tokens": tokens, "steps": steps}

    def conditions(self, task: Mapping[str, Any]) -> str:
        """A policy change invalidates estimates made under the previous one."""

        limits = None
        if self._step_settings is not None:
            low, high, cap = self._step_settings()
            limits = [low.adaptive, low.value, high.adaptive, high.value, cap]
        return json.dumps(
            [self._policy().to_json(), self._enabled("order_adaptive"), limits], sort_keys=True
        )

    def authorize(self, task: Mapping[str, Any], estimated: Mapping[str, int]) -> bool:
        """Time must remain, and tokens too when the policy caps them."""

        self._admit(0)
        policy = self._policy()
        fixed = task.get("placement")
        if not isinstance(fixed, Mapping):
            return False  # An older task without a frozen placement cannot silently acquire one.
        seat, model = fixed["seat"], fixed["model"]
        role = SEAT_ROLE.get(seat, "")
        if (
            not policy.allows_order(model, role, seat)
            or fixed["effort"] != requested_effort(policy.reasoning, model, role)
            or not self._eligible(model, role)
        ):
            return False
        if self._step_settings is not None and estimated.get("steps", 0) <= 0:
            return False
        return estimated.get("seconds", 0) > 0 and (
            not policy.max_tokens or estimated.get("tokens", 0) > 0
        )

    def checkpoint_valid(self, result: Mapping[str, Any]) -> bool:
        """An unverified reference is not permission to create another attempt."""

        return self._checkpoint is not None and self._checkpoint(result)
