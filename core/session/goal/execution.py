# --------------------------------------------------------------------------
# Info      :   Drive an explicitly started goal on the current logical session.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Each continuation needs a committed turn and a fresh delivery permit; browsing never starts work.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio

from core.prompt.input import SubmittedInput
from core.session.goal.goal import GoalCheckpoint, GoalRefused, GoalRun, ROUNDS, opening
from core.session.input.messages import DeliveryUncertain
from core.session.state import SessionState


OPEN_WAIT = 180.0
"""How long a goal sent as the first message waits for its new session to connect."""


class GoalExecution:
    def __init__(
        self,
        sessions,
        delivery,
        *,
        apply_pending,
        mode,
        spawn,
        changed,
        unconfirmed,
        titled,
        released,
    ):
        self._released = released
        self._sessions, self._delivery, self._apply, self._mode = (
            sessions,
            delivery,
            apply_pending,
            mode,
        )
        self._spawn, self._changed, self._unconfirmed, self._titled = (
            spawn,
            changed,
            unconfirmed,
            titled,
        )

    @staticmethod
    def checkpoint(session):
        store = getattr(session.controller, "goal_checkpoint", None)
        return store(lambda: session.in_history) if store else GoalCheckpoint(None, lambda: True)

    def clear(self, session):
        try:
            return session.goals.clear(self.checkpoint(session))
        finally:
            self._changed(session)

    def _allowed(self, session, source):
        return (
            self._sessions.for_handle(source) is session
            and source.state is SessionState.READY
            and not session.queue
            and not session.switching
            and self._mode(session) != "spec"
            and not self._delivery.awaiting_plan(source)
        )

    async def _dispatch(self, session, source, goal, prompt, current):
        def allowed():
            return current() and self._allowed(session, source)

        if not allowed():
            raise GoalRefused("会话、待确认计划或模式已改变，目标没有发出。")
        permit = await self._delivery.prepare(
            session, source, SubmittedInput(goal.text, ()), allowed
        )
        return permit.dispatch(
            lambda: session.selection.dispatch(
                session.row if session.in_history else "",
                lambda: session.goals.dispatch(
                    goal, self.checkpoint(session), lambda: source.send_prompt(prompt)
                ),
            )
        )

    async def _opened(self, session, source):
        """Wait for a new session to connect; a closed, replaced or failed one refuses the goal."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + OPEN_WAIT
        while source.state is SessionState.OPENING:
            if self._sessions.for_handle(source) is not session or loop.time() > deadline:
                raise GoalRefused("会话没有连上，目标没有发出。")
            await asyncio.sleep(0.05)
        if self._sessions.for_handle(source) is not session:
            raise GoalRefused("会话已经关闭，未启动目标。")
        return source

    async def start(self, session, text):
        if not isinstance(text, str) or not text.strip():
            raise GoalRefused("用法：/goal 目标，例如 /goal 让所有测试通过。")
        text = text.strip()
        source = session.controller
        if self._sessions.for_handle(source) is not session:
            raise GoalRefused("会话已经关闭，未启动目标。")
        if source.state is SessionState.OPENING and session.preparation.task is None:
            source = await self._opened(session, source)  # A goal can be the first message.
        if source.state is not SessionState.READY or session.preparation.task is not None:
            raise GoalRefused("会话还没就绪，或这一轮还在运行：结束后再设目标。")
        if session.queue:
            raise GoalRefused("还有排队的消息没有发出：它们发完后再设目标。")
        if self._mode(session) == "spec":
            raise GoalRefused("Plan 模式只出方案、不动手，做不了目标：先用 /plan 回到 Auto。")
        resuming, accepted = text.lower() == "resume", False
        try:
            goal = GoalRun.requested(text, self.checkpoint(session))
            with session.preparation.current(), session.goals.preparing() as current:
                if session.selection.target is not None:
                    await self._apply(session)
                source = session.controller
                accepted = await self._dispatch(
                    session,
                    source,
                    goal,
                    goal.next_message() if resuming else opening(goal.text),
                    current,
                )
                if not accepted:
                    raise GoalRefused("现在不能发送：会话没有就绪。")
        finally:
            if not accepted:
                self._delivery.discard_title(session)
            self._changed(session)
        if not resuming or getattr(source, "active_team", None) is None:
            self._titled(session, goal.text)
        source.transcript.add_notice(
            f"目标已{'恢复' if resuming else '设定'}：{goal.text}\n模型会一轮轮做下去，每轮都把目标交给它对照结果判断，最多 {ROUNDS} 轮；完成或需要你时会停下，点「停止」随时结束。"
        )
        self._changed(session)

    def pause(self, session, notice, *, finished=False):
        try:
            session.goals.pause(self.checkpoint(session), finished=finished)
        except GoalRefused as error:
            self._unconfirmed(session)
            notice = f"目标已暂停，未确认完成：{error}"
        session.controller.transcript.add_notice(notice)
        self._changed(session)

    def advance(self, session):
        source, goal = session.controller, session.goals.active
        if (
            goal is None
            or self._sessions.for_handle(source) is not session
            or session.preparation.task is not None
        ):
            return
        outcome = session.goals.after_turn(
            source, require_receipt=hasattr(source, "goal_checkpoint")
        )
        if outcome.notice:
            self.pause(session, outcome.notice, finished=outcome.finished)
        elif outcome.note:
            source.transcript.add_notice(outcome.note)
        if not outcome.prompt:
            return
        turn = source.transcript.turns[-1]

        def owns():
            return session.goals.active is goal and self._sessions.for_handle(source) is session

        def current():
            return (
                owns()
                and source.transcript.turns
                and source.transcript.turns[-1] is turn
                and session.selection.target is None
            )

        async def follow():
            try:
                if not await self._dispatch(session, source, goal, outcome.prompt, current):
                    self.pause(session, "目标先停下了：下一轮没能发出（会话不能接收消息）。")
            except DeliveryUncertain as error:
                # GoalRun retains an uncertain checkpoint. Pausing would replace it with a retryable one.
                if self._sessions.for_handle(source) is session:
                    source.transcript.add_notice(str(error))
            except Exception as error:
                if owns():
                    self.pause(
                        session, f"目标先停下了：下一轮没有发出；检查设置后可恢复目标。{error}"
                    )
            finally:
                if self._sessions.for_handle(source) is session:
                    self._changed(session)

        def finished(task):
            if self._sessions.for_handle(source) is not session:
                session.goals.detach(goal)
            else:
                if task.cancelled() and owns():
                    self.pause(session, "目标先停下了：下一轮的发送准备已停止。")
                self._released(session, source)

        session.preparation.start(lambda: self._spawn(follow()), finished)
