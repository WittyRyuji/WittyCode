# --------------------------------------------------------------------------
# Info      :   Supply the production work policy and expert preparation for V1.2 work orders.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Built by the Fusion Main session; planning reuses the Harness plan guidance, and
#               preparation opens one private expert session per accepted task.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Planning, estimates, authorization and expert preparation behind the six work-order operations."""

from __future__ import annotations

import json
import time
from collections.abc import Mapping
from functools import partial
from typing import TYPE_CHECKING, Any

from core.fusion.backends import GUARDED
from core.fusion.job_store import DomainError
from desktop.core.fusion.session_driver import PreparedOrder
from core.harness import compact
from core.harness.planning import generation_prompt
from core.provider.inference import Shape, build_request
from core.prompt.items import user_message

if TYPE_CHECKING:
    from core.fusion.expert import Expert
    from desktop.core.fusion.runtime import FusionRuntime
    from core.harness.attempt import Status
    from core.harness.result import ExecutionFacts

PLAN_FORMAT = generation_prompt(
    'Answer with one JSON object and nothing else: {"tasks":[{"id":"a","goal":"one deliverable",'
    '"paths":["src"],"acceptance":"how it is checked","deps":[]}]}. Use short local ids, list the '
    "project paths each task may touch, and give dependencies by local id. Do not choose models, "
    "budgets or experts."
)
DEFAULT_STEPS = 24


class RuntimeWorkPolicy:
    """Answer the protocol's planning and resource questions from the Main session's Fusion policy."""

    def __init__(self, runtime: FusionRuntime) -> None:
        """Keep the runtime; its policy is read at each decision, never copied."""

        self.runtime = runtime

    def planner(self) -> str:
        """The first seat model this session can request directly: L1, else L2 (Devin and Factory run their own loop)."""

        policy = self.runtime.registry.policy
        model = next(
            (m for m in (policy.main, policy.seat_model("L2")) if not m.startswith(GUARDED)), ""
        )
        if not model:
            raise DomainError(
                409, "Neither the L1 nor the L2 model can be requested directly to draft the plan"
            )
        return model

    async def draft(self, goal: str, constraints: Any) -> str:
        """Ask the planning seat model for a structured proposal; plan_init validates and stores it."""

        from core.fusion.backends import native_model

        parent = self.runtime.parent
        model = native_model(self.planner())
        body = "Goal:\n" + goal
        if constraints not in (None, "", {}, []):
            body += "\n\nConstraints:\n" + json.dumps(constraints, ensure_ascii=False)
        request = build_request(
            model=model,
            instructions=PLAN_FORMAT,
            items=[user_message(body)],
            tools=[],
            reasoning=None,
            shape=Shape(
                encrypted_reasoning=False,
                reasoning_summary=None,
                parallel_tool_calls=False,
                cache_developer_instructions=False,
            ),
        )
        return await compact.ask(parent.manager.stream, model, None, "", [], request=request)

    def estimate(
        self, task: Mapping[str, Any], previous: Mapping[str, Any] | None, used: Mapping[str, int]
    ) -> Mapping[str, int]:
        """What is left of the policy's per-task time and token allowance after the recorded use."""

        policy = self.runtime.registry.policy
        seconds = max(policy.max_seconds - int(used.get("seconds", 0)), 0)
        tokens = max(policy.max_tokens - int(used.get("tokens", 0)), 0) if policy.max_tokens else 0
        return {"seconds": seconds, "tokens": tokens, "steps": DEFAULT_STEPS}

    def conditions(self, task: Mapping[str, Any]) -> str:
        """A policy change invalidates estimates made under the previous one."""

        return json.dumps(self.runtime.registry.policy.to_json(), sort_keys=True)

    def authorize(self, task: Mapping[str, Any], estimated: Mapping[str, int]) -> bool:
        """Time must remain, and tokens too when the policy caps them."""

        policy = self.runtime.registry.policy
        return estimated.get("seconds", 0) > 0 and (
            not policy.max_tokens or estimated.get("tokens", 0) > 0
        )

    def checkpoint_valid(self, result: Mapping[str, Any]) -> bool:
        """Only a result that names a native checkpoint can be resumed."""

        return bool(result.get("checkpoint"))


def _packet(task: Mapping[str, Any], previous: Mapping[str, Any] | None) -> str:
    """The expert's first message: the task facts only, with the earlier formal result when resuming."""

    lines = ["Work order task.", "Goal: " + str(task.get("goal", ""))]
    if task.get("acceptance"):
        lines.append("Acceptance: " + str(task["acceptance"]))
    if task.get("paths"):
        lines.append("Paths: " + ", ".join(task["paths"]))
    if previous:
        lines.append("Previous formal result: " + json.dumps(previous, ensure_ascii=False))
    return "\n".join(lines)


def _attempt(child: Any) -> tuple[str, list[str], list[str]]:
    """The expert's last answer, the writes that went through and the actions WittyCode refused."""

    items = child.saved.items
    calls = {i.get("call_id"): i for i in items if i.get("type") == "function_call"}
    registry = getattr(getattr(child, "_tools", None), "registry", None)
    wrote, refused = [], []
    for item in items:
        call = (
            calls.get(item.get("call_id")) if item.get("type") == "function_call_output" else None
        )
        if call is None:
            continue
        output = str(item.get("output", ""))
        if output.startswith("Refused"):
            refused.append(f"{call.get('name')}: {output[:160]}")
            continue
        spec = registry.get(call.get("name")) if registry is not None else None
        if spec is not None and spec.kind == "edit":
            try:
                path = json.loads(call.get("arguments") or "{}").get("file_path")
            except ValueError:
                path = None
            wrote.append(f"{call.get('name')} {path}" if path else str(call.get("name")))
    answer = ""
    for item in reversed(items):
        if item.get("type") == "message" and item.get("role") == "assistant":
            answer = " ".join(
                c.get("text", "") for c in item.get("content", []) if isinstance(c, dict)
            ).strip()
            break
    return answer, wrote, refused


def _formal(
    runtime: FusionRuntime, expert: Expert, child: Any, facts: ExecutionFacts, status: Status
) -> Mapping[str, Any]:
    """Settle one attempt into the protocol's formal result; nothing is inferred beyond the facts.

    The result carries the expert's own answer, the writes that went through and any refused action,
    so Main judges the delivery from evidence; the expert's row in the team bar follows the outcome."""

    code, reason = (
        (status[0], status[1])
        if isinstance(status, (list, tuple)) and len(status) > 1
        else (status, "")
    )
    done = code == 0 and facts.committed
    expert.status = "done" if done else "interrupted" if code == 2 else "failed"
    expert.finished_at = time.time()
    runtime._checkpoint()
    runtime.parent._changed()
    used = getattr(child, "usage", None)
    steps = facts.end.steps if facts.end is not None else 0
    answer, wrote, refused = _attempt(child)
    remaining = [f"Refused {item}" for item in refused]
    if not done:
        remaining.append("Inspect the attempt before retrying")
    return {
        "outcome": "completed" if done else "cancelled" if code == 2 else "failed",
        "reason": (
            answer[:1000]
            or str(reason)
            or ("The expert attempt finished" if done else "The expert attempt did not finish")
        ),
        "usage": {"tokens": int(getattr(used, "total", 0) or 0), "steps": int(steps or 0)},
        "completed": wrote,
        "remaining": remaining,
    }


WRITING_LEVELS = ("code", "full")
"""Main permission levels that edit without asking; an expert cannot ask the user, so "ask" grants it nothing."""


async def prepare_order(
    runtime: FusionRuntime, task: Mapping[str, Any], previous: Mapping[str, Any] | None
) -> PreparedOrder:
    """Open one private worker session for the task.

    The plan's paths are not a grant by themselves: the expert may write them only when Main itself
    may edit without asking; otherwise it reads."""

    from core.fusion.backends import native_model
    from core.provider.openai.models import split_speed_model
    from desktop.core.fusion.expert_view import ExpertView
    from desktop.core.session.conversation import HarnessSession

    parent = runtime.parent
    level = (await parent._ensure_tools()).level
    writes = tuple(task.get("paths") or ()) if level in WRITING_LEVELS else ()
    model = runtime.registry.policy.seat_model("L2")
    # One expert per pushed task, shown in the team bar like any Fusion expert and named by the task goal.
    goal = " ".join(str(task.get("goal", "")).split())
    label = goal if len(goal) <= 80 else goal[:79] + "…"
    expert = runtime.registry.assign_workstream(
        label or task["task_id"],
        tuple(task.get("paths") or ()),
        model,
        "worker",
        seat="L2",
        reuse=False,
    )
    expert.task, expert.status, expert.started_at = (
        str(task.get("goal", "")),
        "running",
        time.time(),
    )
    runtime._checkpoint()
    view = runtime.agents.setdefault(expert.id, ExpertView(expert))
    child = HarnessSession(
        manager=parent.manager,
        project=parent.project,
        session_id=expert.session_id,
        requested_model=native_model(model),
        reasoning=runtime._expert_effort(expert, None) or "",
        speed=model if split_speed_model(model) else None,
        autonomy=parent.autonomy,
        _fusion_parent=parent,
        expert_usage=runtime.record_expert_usage,
    )
    child.saved.origin = {"app": "fusion", "parent": parent.session_id, "expert": expert.id}
    parent.manager.controllers.append(child)
    view.controller = child
    await child.open_new()
    await child._save_durable(required=True)
    parent._changed()
    return PreparedOrder(
        expert.id,
        child,
        _packet(task, previous),
        partial(_formal, runtime, expert, child),
        write_paths=writes,
    )
