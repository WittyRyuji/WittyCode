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
from collections.abc import Mapping
from itertools import zip_longest
from typing import Any

from core.fusion.allocation import SEAT_ROLE
from core.fusion.backends import GUARDED
from core.fusion.reasoning import requested_effort
from core.fusion.job_store import DomainError
from core.harness import compact
from core.harness.planning import generation_prompt
from core.provider.inference import Shape, build_request
from core.prompt.items import user_message

PLAN_FORMAT = generation_prompt(
    'Answer with one JSON object and nothing else: {"tasks":[{"id":"a","goal":"one deliverable",'
    '"paths":["src"],"acceptance":"how it is checked","deps":[]}]}. Use short local ids, list the '
    "project paths each task may touch, and give dependencies by local id. Do not choose models, "
    "budgets or experts."
)
DEFAULT_STEPS = 24


class RuntimeWorkPolicy:
    """Answer the protocol's planning and resource questions from the Main session's Fusion policy."""

    def __init__(self, policy, stream) -> None:
        """Read the current policy at each decision, including the final delivery fence."""

        self._policy, self._stream = policy, stream

    def place(self, ordinal: int) -> tuple[str, str, str | None]:
        """Fixed baseline: alternate configured pools in order, skipping empty slots, then repeat."""
        policy = self._policy()
        roster = [
            (seat, model)
            for pair in zip_longest(policy.workers, policy.lights)
            for seat, model in zip(("L2", "L3"), pair)
            if model is not None
        ]
        seat, model = roster[ordinal % len(roster)]
        return seat, model, requested_effort(policy.reasoning, model, SEAT_ROLE[seat])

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
        return await compact.ask(self._stream, model, effort, "", [], request=request)

    def estimate(
        self, task: Mapping[str, Any], previous: Mapping[str, Any] | None, used: Mapping[str, int]
    ) -> Mapping[str, int]:
        """What is left of the policy's per-task time and token allowance after the recorded use."""

        policy = self._policy()
        seconds = max(policy.max_seconds - int(used.get("seconds", 0)), 0)
        tokens = max(policy.max_tokens - int(used.get("tokens", 0)), 0) if policy.max_tokens else 0
        return {"seconds": seconds, "tokens": tokens, "steps": DEFAULT_STEPS}

    def conditions(self, task: Mapping[str, Any]) -> str:
        """A policy change invalidates estimates made under the previous one."""

        return json.dumps(self._policy().to_json(), sort_keys=True)

    def authorize(self, task: Mapping[str, Any], estimated: Mapping[str, int]) -> bool:
        """Time must remain, and tokens too when the policy caps them."""

        policy = self._policy()
        fixed = task.get("placement")
        if not isinstance(fixed, Mapping):
            return False  # An older task without a frozen placement cannot silently acquire one.
        seat, model = fixed["seat"], fixed["model"]
        role = SEAT_ROLE.get(seat, "")
        if not policy.allows_order(model, role, seat) or fixed["effort"] != requested_effort(
            policy.reasoning, model, role
        ):
            return False
        return estimated.get("seconds", 0) > 0 and (
            not policy.max_tokens or estimated.get("tokens", 0) > 0
        )

    def checkpoint_valid(self, result: Mapping[str, Any]) -> bool:
        """Only a result that names a native checkpoint can be resumed."""

        return bool(result.get("checkpoint"))
