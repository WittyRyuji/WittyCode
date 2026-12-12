# --------------------------------------------------------------------------
# Info      :   Admit a user or work-order message and submit one bound attempt.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Reject without sending before arming the session slot; preserve packed authorization limits.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import time
from collections.abc import Callable, Sequence

from core.extension.hooks import PromptContext, PromptEvent
from core.fusion.recovery import restore as fusion_recovery
from core.fusion.recovery.manual import resume_notice
from core.fusion.recovery.decisions import RecoveryDecisions
from core.harness.attempt import start_turn
from core.prompt.attachment import DEFAULT_PROMPT, Attachment
from core.prompt.outgoing import assemble
from core.provider.openai.errors import (
    ChatGPTError,
)
from core.provider.chatgpt.models import split_speed_model
from core.session.record import replay as saved_history
from core.session.input.messages import DeliveryRejected
from core.session.state import PLAN, SessionState
from core.harness.checkpoint import TurnDispatch
from core.session.turn.execution import SubmittedTurn
from core.session.turn.lifetime import discard_unstarted


class PlanRevisionRejected(ChatGPTError, DeliveryRejected):
    """The plan could not be checkpointed; no replacement turn reached the backend."""


def submit(
    session,
    text: str,
    attachments: Sequence[Attachment] = (),
    *,
    approved_plan: str = "",
    packed_context: bool = False,
    packed_hooks: PromptContext | None = None,
    work_order_steps: int | None = None,
    resume_target: fusion_recovery.ResumeTarget | None = None,
    on_provider_accept: Callable[[], None] | None = None,
) -> bool:
    text = text.strip()
    attachments = tuple(attachments)
    if attachments and not text:
        text = DEFAULT_PROMPT
    if resume_target is not None and (
        session.active_team is None or resume_target.kind != "simple"
    ):
        return False
    if work_order_steps is not None and session._fusion_parent is None:
        return False  # Only an expert dispatch can supply this extra budget.
    if not text or session.state is not SessionState.READY:
        return False
    if session.saved.plan.get("status") == "pending":
        if session.mode != PLAN:
            session.transcript.add_notice(
                "计划仍待确认；请切回 Plan 并明确执行或修改，切换模式和普通回复不会批准计划。"
            )
            session._changed()
            return False
        previous = session.saved.plan
        session.saved.plan = {}
        try:
            session.checkpoints.now(required=True)
        except BaseException as error:
            session.saved.plan = previous
            if isinstance(error, ChatGPTError):
                raise PlanRevisionRejected(error.message, code=error.code) from error
            raise
    rt = session.active_team
    if rt is not None:
        eligible = (
            session._fusion_parent is None
            and session.mode != PLAN
            and not approved_plan
            and (rt.registry.plans or rt.gates.on("v3") and rt.gates.on("inject"))
            and not attachments
            and not (session.handoff and not session.handoff.empty)
            and session.saved.turns
        )
        handled, resume_target = session.team.resume.select(
            session.saved, text, enabled=eligible, attachments=attachments, target=resume_target
        )
        if handled is not None:
            session._changed()
            return handled
    # A Fusion pack already carries brief-based recall instead of the memory preface.
    preface = "" if packed_context else session.preface
    context = packed_hooks or session.manager.hooks.prompt(
        PromptEvent(
            session.engine,
            session.project,
            text,
            frozenset(session.recalled),
            first=bool(preface),
            internal=session._fusion_parent is not None,
        )
    )
    payload = assemble(
        text,
        attachments,
        handoff=session.handoff,
        preface=preface,
        hook=context.text,
        recalled=context.ids,
        approved_plan=approved_plan,
        resume=resume_notice(resume_target) if resume_target is not None else "",
    )
    if packed_hooks is not None and (payload.text != text or payload.attachments):
        return False  # Never send an unmetered suffix or attachment as part of a frozen dispatch.
    session._proposed_plan = ""
    session.team.title.pending = None
    session.used_at = session.active_at = time.time()
    session.state = SessionState.RUNNING
    session.transcript.output_probe = session._output_so_far
    turn = session.transcript.start_turn(
        text,
        attachments,
        handoff=payload.carried,
    )
    if context.notice:
        session.transcript.add_notice(context.notice)
    session.input_receipt.bind(turn, payload)
    session.slot.begin(
        turn, session.saved, model=session.model, reasoning=session.reasoning, mode=session.mode
    )
    session.slot.dispatch = TurnDispatch(
        session.saved,
        session.checkpoints,
        current=lambda: session.slot.turn is turn,
        discard_first=session.manager.sessions.discard_first_prompt,
        publish=lambda: session._notify("history"),
    )
    if rt is not None:
        rt.declarations.begin(
            turn,
            target=resume_target,
            approved=bool(approved_plan),
        )
        if resume_target is not None:
            session.transcript.add_notice(saved_history.FUSION_RESUMING)
        session.active_team.metrics.begin(turn, session.session_id, session.usage)
        session.active_team.ratings.start()
        RecoveryDecisions.release(session._tools)
    session.transcript.set_working_state("thinking")
    request = SubmittedTurn(
        turn,
        payload.text,
        payload.attachments,
        session.slot.record,
        session.slot.dispatch,
        session.slot.model,
        session.slot.reasoning,
        session.slot.mode == PLAN,
        bool(packed_hooks),
        speed_choice(session),
    )
    session.slot.task = start_turn(
        session._spawn,
        lambda: request.run(session),
        status=turn.result_status,
        discard=lambda: discard_unstarted(session, turn),
        on_accept=on_provider_accept,
        step_ceiling=work_order_steps,
    )
    session._notify("state")
    session._changed()
    return True


def speed_choice(session) -> tuple[str, str] | str | None:
    if session.active_team is not None:
        main = session.active_team.registry.policy.main
        return main if split_speed_model(main) else None
    return session.speed
