# --------------------------------------------------------------------------
# Info      :   Plan mode of an own-loop conversation: submit, approve and restore a proposed plan.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-07
# Guide     :   One owner per session; the session keeps one-line entries for its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Plan mode of an own-loop conversation: submit, approve and restore a proposed plan.

A turn in Plan mode may submit one plan; approving it switches to Auto and sends the approved text
as the next turn. A start that fails puts the plan back, still waiting for approval."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any

from core.session.state import PLAN, SessionState


class PlanMode:
    def __init__(self, host: Any) -> None:
        self.host = host

    def explain_pending(self) -> None:
        """A model or a reasoning level chosen while a turn runs is the next turn's: say so, so that the chip and the turn do not
        seem to disagree."""
        host = self.host
        if host.state is not SessionState.RUNNING or host.slot.turn is None or not host.slot.model:
            return
        changes: list[str] = []
        if host.model != host.slot.model:
            now, was = (
                host.manager.model_info(host.model),
                host.manager.model_info(host.slot.model),
            )
            changes.append(
                f"模型改为「{now.display_name if now else host.model}」（这一轮仍用「{was.display_name if was else host.slot.model}」）"
            )
        if (host.reasoning or "") != host.slot.reasoning:
            changes.append(
                f"推理强度改为「{host.reasoning or '默认'}」（这一轮仍用「{host.slot.reasoning or '默认'}」）"
            )
        if host.mode != host.slot.mode:
            changes.append(
                f"模式改为「{'Plan' if host.mode == PLAN else 'Auto'}」（这一轮仍是「{'Plan' if host.slot.mode == PLAN else 'Auto'}」）"
            )
        if changes:
            host.transcript.add_notice("、".join(changes) + "，从下一条消息起生效。")

    def submit(self, text: str) -> None:
        host = self.host
        if host._proposed_plan:
            raise ValueError("This turn already submitted a plan.")
        host._proposed_plan = text

    def approve(self, plan_id: str) -> bool:
        host = self.host
        plan = host.saved.plan
        if (
            host.state is not SessionState.READY
            or host.mode != PLAN
            or plan.get("status") != "pending"
            or plan.get("id") != plan_id
            or not isinstance(plan.get("text"), str)
        ):
            return False
        previous = plan
        bound = host.saved.origin.get("fusionWorkPlan")
        if (
            host.active_team is not None
            and isinstance(bound, Mapping)
            and bound.get("plan") == plan_id
        ):
            host.transcript.add_notice(
                "旧版冻结计划仅供查阅，不能授权新工单。请修改方案或新建计划。"
            )
            host._changed()
            return False
        host.saved.plan = {
            "id": plan["id"],
            "text": plan["text"],
            "status": "approved",
            "execution": "starting",
        }
        host.mode = "auto"
        try:
            host.checkpoints.now(required=True)
        except BaseException:
            host.saved.plan = previous
            host.mode = PLAN
            raise
        old_task = host.slot.task
        try:
            if host.send_prompt("请执行我刚批准的方案。", approved_plan=plan["text"]):
                return True
        except BaseException:
            self.restore_unstarted(previous, old_task)
            raise
        self.restore_unstarted(previous, old_task)
        return False

    def restore_unstarted(self, plan: dict[str, str], old_task: asyncio.Task[Any] | None) -> None:
        host = self.host
        # A synchronous start failure must not leave a phantom running turn or consume the only approval button.
        if host.slot.task is not old_task and host.slot.task is not None:
            host.slot.task.cancel()
        if host.slot.turn is not None:
            host.transcript.abort_turn("启动失败，计划仍等待确认。")
        if signal := host.slot.release(host.slot.turn):
            signal.set()
        host.state = SessionState.READY
        host.mode = PLAN
        host.saved.plan = plan
        host.checkpoints.now(required=True)
        host._notify("state")
        host._changed()
