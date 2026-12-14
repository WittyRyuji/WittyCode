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

from collections.abc import Callable

from core.error.base import ui_text
from core.fusion.recovery import ledger
from core.fusion.plan import verification_case
from core.harness.command_call import DENY
from core.prompt.interaction import ChoiceKey, QuestionPrompt, QuestionView

_CHOICES = (ChoiceKey("recovery.done"), ChoiceKey("recovery.other"))


def _pending_questions(plan):
    for name, case in plan["cases"].items():
        if case.get("reserved") or case["next"] not in verification_case.STAGES:
            continue
        request = case.get("recoveryRequest") or {}
        if (
            request.get("status") == "pending"
            and request.get("revision", case["revision"]) == case["revision"]
            and request.get("stage", case["next"]) == case["next"]
        ):
            yield name, case, request


class RecoveryDecisions:
    def __init__(
        self,
        *,
        current: Callable[[], tuple[str, dict | None]],
        closing: Callable[[], bool],
        update: Callable,
        changed: Callable[[], None],
    ):
        self._current, self._closing = current, closing
        self._update, self._changed = update, changed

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
                scope = ledger.permission_scope(call, tools)
                if row["scope"] not in (ledger.scope_digest(scope), ledger.digest(scope)):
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
        for name, _, request in _pending_questions(plan):
            question = f"{name}：{request['question']}"
            prompts.append(
                QuestionPrompt(
                    request["id"],
                    request["id"],
                    (QuestionView(0, ui_text("recovery.title"), question, _CHOICES, False),),
                    who="Fusion",
                    options_only=True,
                )
            )
        return prompts

    def answer_question(self, prompt_id, answers):
        _, plan = self._active()
        if plan is None:
            return False
        for _, case, request in _pending_questions(plan):
            if request.get("id") != prompt_id:
                continue
            if answers is not None and (
                not isinstance(answers, (tuple, list))
                or len(answers) != 1
                or answers[0] not in _CHOICES
            ):
                return False
            approved = bool(answers and answers[0] == _CHOICES[0])
            status = "approved" if approved else "declined"
            self._update(
                case,
                recoveryRequest={**request, "status": status},
                answeredRequests={**case.get("answeredRequests", {}), prompt_id: status},
                resumeSignal={
                    "id": prompt_id,
                    "approved": approved,
                    "requestKind": "recoveryRequest",
                },
            )
            self._changed()
            return True
        return False
