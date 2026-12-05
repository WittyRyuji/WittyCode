# --------------------------------------------------------------------------
# Info      :   Own pending approvals and questions for a physical session's live turn.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Register before notifying observers; never accept an answer for another turn.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio

from core.prompt.interaction import APPROVAL_OPTIONS, answer_text
from core.session.turn import PromptStatus


class TurnPrompts:
    def __init__(self, transcript, current, changed):
        self._log, self._current, self._changed = transcript, current, changed
        self._waiting = {}

    async def permission(self, call, tools) -> str:
        owner = self._current()
        if (
            owner is None
            or owner is not self._log.active_turn
            or tools is None
            or call.call_id not in owner.tools
        ):
            return "cancel"
        prompt = self._log.add_permission_prompt(
            [call.call_id], [tools.action(call)], APPROVAL_OPTIONS
        )
        return await self._wait(owner, prompt) or "cancel"

    async def question(self, call, views, who):
        owner = self._current()
        if owner is None or owner is not self._log.active_turn:
            return None
        prompt = self._log.add_question_prompt(call.call_id, views, who=who)
        return await self._wait(owner, prompt)

    async def _wait(self, owner, prompt):
        if prompt is None or prompt.status is not PromptStatus.PENDING:
            self._changed()
            return None
        future = asyncio.get_running_loop().create_future()
        self._waiting[prompt.id] = owner, future
        try:
            self._changed()
            return await future
        except asyncio.CancelledError:
            self._log.expire_prompt(prompt.id)
            raise
        finally:
            self._waiting.pop(prompt.id, None)
            self._changed()

    def _future(self, prompt_id):
        entry = self._waiting.get(prompt_id)
        if entry is None:
            return None
        owner, future = entry
        if owner is not self._current() or owner is not self._log.active_turn or future.done():
            return None
        return future

    def answer_permission(self, prompt_id, value) -> bool:
        future = self._future(prompt_id)
        if future is None or not self._log.answer_permission(prompt_id, value):
            return False
        future.set_result(value)
        return True

    def answer_question(self, prompt_id, answers) -> bool:
        future = self._future(prompt_id)
        if future is None:
            return False
        texts = None if answers is None else [answer_text(answer) for answer in answers]
        if not self._log.answer_question(prompt_id, texts):
            return False
        future.set_result(
            None if answers is None else [a if isinstance(a, str) else list(a) for a in answers]
        )
        return True

    def expire(self):
        self._log.expire_prompts()
        self.settle()

    def settle(self):
        for prompt_id, (owner, future) in list(self._waiting.items()):
            prompt = self._log.prompt(prompt_id)
            if (
                owner is not self._current()
                or prompt is None
                or prompt.status is not PromptStatus.PENDING
            ):
                self._log.expire_prompt(prompt_id)
                self._waiting.pop(prompt_id, None)
                if not future.done():
                    future.set_result(None)
