# --------------------------------------------------------------------------
# Info      :   Apply cancellation, compaction and replies to the owning conversation execution.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   A scheduled stop belongs to the observed turn, not the next turn to use the same handle.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from core.session.state import SessionState
from core.session.turn.record import TurnStatus


class RunControl:
    def __init__(self, sessions, *, spawn, pause_goal):
        self._sessions, self._spawn, self._pause_goal = sessions, spawn, pause_goal

    def stop(self, session) -> None:
        if not self._sessions.owns(session) or session.preparation.cancel():
            return
        source = session.controller
        if source.busy:
            turn = source.transcript.active_turn

            async def interrupt():
                if (
                    self._sessions.for_handle(source) is session
                    and source.busy
                    and source.transcript.active_turn is turn
                ):
                    await source.interrupt()

            self._spawn(interrupt())
        elif cancel := getattr(source, "cancel_waiting_fusion", None):
            if cancel() and session.goals.active is not None:
                self._pause_goal(session, "目标已取消，未标记完成。")

    def reconnect(self, session) -> None:
        source = session.controller

        async def resume():
            if self._sessions.for_handle(source) is session and source.state is SessionState.DEAD:
                await source.reconnect()

        if source.state is SessionState.DEAD:
            self._spawn(resume())

    def compact(self, session, *, unsupported: str) -> str | None:
        start = getattr(session.controller, "start_compaction", None)
        if start is None:
            return unsupported
        if not any(
            turn.user_block is not None and turn.status is TurnStatus.DONE
            for turn in session.controller.transcript.turns
        ):
            return "还没有对话可以压缩。"
        if session.queue:
            return "还有排队的消息没有发出：它们发完后再压缩。"
        if session.goals.active is not None:
            return "目标还在进行：先用「/goal off」取消它，或等它结束，再压缩。"
        return start()

    def approve(self, session, plan_id) -> bool:
        approve = getattr(session.controller, "approve_plan", None)
        return bool(
            self._sessions.owns(session)
            and not session.switching
            and not session.queue
            and approve
            and approve(plan_id)
        )

    def answer(self, session, prompt_id, value, *, permission: bool, agent_id=None) -> bool:
        if not self._sessions.owns(session) or not isinstance(prompt_id, str):
            return False
        source = session.controller
        if agent_id:
            answer = getattr(
                source, "answer_agent_permission" if permission else "answer_agent_question", None
            )
            return bool(isinstance(agent_id, str) and answer and answer(agent_id, prompt_id, value))
        answer = getattr(source, "answer_permission" if permission else "answer_question", None)
        return bool(answer and answer(prompt_id, value))
