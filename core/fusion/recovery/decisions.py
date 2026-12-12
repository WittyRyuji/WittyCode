# --------------------------------------------------------------------------
# Info      :   Bind recovery decisions to an active plan, an owner and the quoted scope.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Persist a decision before publishing it; a recovery card cannot start a run.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Apply user answers and one-shot permissions; transport and execution are not dependencies."""

from __future__ import annotations

import math
from collections.abc import Callable

from core.fusion.budget import case as case_budget
from core.fusion.recovery import ledger
from core.fusion.plan import verification_case
from core.harness.command_call import DENY
from core.prompt.interaction import QuestionView
from core.session.turn.record import QuestionPrompt

_CHOICES = {
    "budgetRequest": ("批准此次额度", "不增加，改用其他方案"),
    "recoveryRequest": ("已完成必要操作", "无法提供，改用其他方案"),
}


def _pending_questions(plan):
    for name, case in plan["cases"].items():
        if case.get("reserved") or case["next"] not in verification_case.STAGES:
            continue
        for field in _CHOICES:
            request = case.get(field) or {}
            if (
                request.get("status") == "pending"
                and request.get("revision", case["revision"]) == case["revision"]
                and request.get("stage", case["next"]) == case["next"]
            ):
                yield name, case, field, request


class RecoveryDecisions:
    def __init__(
        self,
        *,
        current: Callable[[], tuple[str, dict | None]],
        closing: Callable[[], bool],
        update: Callable,
        changed: Callable[[], None],
        limits: Callable[[], dict[str, int]],
    ):
        self._current, self._closing = current, closing
        self._update, self._changed, self._limits = update, changed, limits

    def _active(self):
        if self._closing():
            return "", None
        key, plan = self._current()
        return (
            (key, plan)
            if plan and plan.get("activated") and not plan.get("cancelled")
            else ("", None)
        )

    def bind(self, tools, key, name, owner):
        def active():
            selected, plan = self._active()
            if plan is None or selected != key:
                return False
            current = plan.get("mainRecovery") if name is None else plan["cases"].get(name)
            return current is owner and owner.get("next") not in ("done", "stopped")

        def ask(call, verdict):
            if not active():
                return "cancel"
            if row := ledger.authorization(owner, call):
                if row["status"] == "pending":
                    return "deferred"
                return (
                    "proceed_once"
                    if row["status"] == "approved" and row["version"] == ledger.owner_version(owner)
                    else "cancel"
                )
            records = owner.get("permissions", {})
            if len(records) >= ledger.MAX_REQUESTS:
                return "cancel"
            row = ledger.permission_request(key, name or "Main", owner, call, tools, verdict.reason)
            if row is None:
                return "cancel"
            self._update(owner, permissions={**records, row["id"]: row})
            self._changed()
            return "deferred"

        def guard(call):
            if not active():
                return "The bound Fusion task is no longer active."
            if row := ledger.authorization(owner, call):
                if row["status"] != "approved" or row["version"] != ledger.owner_version(owner):
                    return "The previous authorization is not available. Do not repeat this exact action."
                if tools.check(call).verdict == DENY:
                    return "Current policy no longer allows the action."
                if verification_case.digest(ledger.permission_scope(call, tools)) != row["scope"]:
                    return (
                        "The current action target or preview differs from what the user approved."
                    )
                spent = {**row, "status": "consumed", "executedCall": call.call_id}
                self._update(owner, permissions={**owner["permissions"], row["id"]: spent})
            return ""

        tools.recovery_ask, tools.recovery_guard = ask, guard
        tools.recovery_pause = (
            (lambda: any(ledger.pending_permissions(owner))) if name is not None else None
        )

    @staticmethod
    def release(tools) -> None:
        """A new Main turn starts without the previous turn's recovery decisions."""
        if tools:
            tools.recovery_ask = tools.recovery_guard = tools.recovery_pause = None

    @staticmethod
    def _grant_update(case, event):
        stage = event["stage"]
        totals = case.get("budgetTotals", {})
        return {
            "grant": event["budget"],
            "budgetReview": None,
            "budgetTotals": {
                **totals,
                stage: {
                    **totals.get(stage, {}),
                    **{d: quote["new"] for d, quote in event["changes"].items()},
                },
            },
        }

    def answer_permission(self, prompt_id, value):
        _, plan = self._active()
        if plan is None or value not in ("proceed_once", "cancel"):
            return False
        for _, owner in ledger.owners(plan):
            pending = owner.get("permissions", {})
            row = pending.get(prompt_id)
            if not row or row["status"] != "pending":
                continue
            if (
                owner.get("reserved")
                or owner.get("next") in ("done", "stopped")
                or row["version"] != ledger.owner_version(owner)
            ):
                return False
            approved = value == "proceed_once"
            self._update(
                owner,
                permissions={
                    **pending,
                    prompt_id: {**row, "status": "approved" if approved else "declined"},
                },
                resumeSignal={
                    "id": prompt_id,
                    "approved": approved,
                    "requestKind": "toolPermission",
                },
            )
            self._changed()
            return True
        return False

    def questions(self):
        _, plan = self._active()
        if plan is None:
            return []
        prompts = [
            ledger.permission_card(row)
            for _, owner in ledger.owners(plan)
            for row in ledger.pending_permissions(owner)
        ]
        for name, _, field, request in _pending_questions(plan):
            if field == "budgetRequest":
                lines = [
                    f"{verification_case.LIMIT_LABELS[d]}：上限 {c['old']} → {c['new']}（可用 {c['left']}，续做需 {c['needed']}）"
                    for d, c in request["event"]["changes"].items()
                ]
                question = (
                    f"{name} 需要提高本工单的固定额度。"
                    + "；".join(lines)
                    + "。只批准本次额度，不授予其他权限。"
                )
            else:
                question = f"{name}：{request['question']}"
            prompts.append(
                QuestionPrompt(
                    request["id"],
                    request["id"],
                    (QuestionView(0, "Fusion 续作", question, _CHOICES[field], False),),
                    who="Fusion",
                    options_only=True,
                )
            )
        return prompts

    def answer_question(self, prompt_id, answers):
        _, plan = self._active()
        if plan is None:
            return False
        for name, case, field, request in _pending_questions(plan):
            if request.get("id") != prompt_id:
                continue
            choices = _CHOICES[field]
            if answers is not None and (
                not isinstance(answers, (tuple, list))
                or len(answers) != 1
                or answers[0] not in choices
            ):
                return False
            approved = bool(answers and answers[0] == choices[0])
            status = "approved" if approved else "declined"
            updates = {
                field: {**request, "status": status},
                "answeredRequests": {**case.get("answeredRequests", {}), prompt_id: status},
                "resumeSignal": {"id": prompt_id, "approved": approved, "requestKind": field},
            }
            if field == "budgetRequest":
                event = request["event"]
                review = case.get("budgetReview") or {}
                if (review.get("id"), case["next"], case["revision"]) != (
                    event["review"],
                    event["stage"],
                    event["revision"],
                ):
                    return False
                if approved:
                    caps = self._limits()
                    unit = plan["spec"]["units"][name]
                    current = case_budget.hard_limits(unit, case=case, stage=case["next"], **caps)
                    consumed = case_budget.usage(case, case["next"])
                    stale = any(
                        current[d] != c["old"] or math.ceil(consumed[d] + c["needed"]) != c["new"]
                        for d, c in event["changes"].items()
                    )
                    if (
                        stale
                        or event["budget"].get("steps", 0) > caps["step_cap"]
                        or event.get("secondsPolicy") != caps["seconds_cap"]
                    ):
                        self._update(
                            case,
                            budgetRequest={**request, "status": "stale"},
                            resumeSignal={"id": prompt_id, "approved": False},
                        )
                        self._changed()
                        return True  # Reforecast; a settings change must not approve a stale quote.
                    updates.update(self._grant_update(case, event))
                    updates["decisions"] = [
                        *case.get("decisions", ()),
                        {**event, "userApproval": prompt_id},
                    ]
            self._update(case, **updates)
            self._changed()
            return True
        return False
