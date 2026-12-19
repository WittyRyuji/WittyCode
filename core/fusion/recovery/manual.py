# --------------------------------------------------------------------------
# Info      :   Resolve an explicit request to continue a simple task without replaying expert deliveries.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Choices and scheduled callbacks belong to the batch that created them, not the next one.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass

from core.error.base import ui_text
from core.fusion.recovery.restore import ResumeTarget, resume_targets, resume_text
from core.prompt.interaction import ChoiceKey, QuestionPrompt, QuestionView

_RESUME_ALL = ChoiceKey("recovery.all")


@dataclass(frozen=True)
class Selection:
    id: str
    text: str
    targets: tuple[ResumeTarget, ...]

    def options(self):
        options = tuple(
            f"{n}. {target.label}"
            if target.label
            else ChoiceKey("recovery.simple", value=f"recovery.simple.{n}", number=n)
            for n, target in enumerate(self.targets, 1)
        )
        return (*options, _RESUME_ALL) if len(options) > 1 else options


@dataclass
class Batch:
    text: str
    pending: list[ResumeTarget]


def current(saved, target):
    _, targets = resume_targets(saved, selected_task=target.task)
    return next((t for t in targets if (t.task, t.kind) == (target.task, target.kind)), None)


class ManualResume:
    def __init__(self):
        self._choice: Selection | None = None
        self._batch: Batch | None = None

    def waiting(self, ready):
        return self._choice is not None or (ready and self._batch is not None)

    def clear(self):
        pending = self._choice is not None or self._batch is not None
        self._choice = self._batch = None
        return pending

    def select(self, saved, text, *, enabled, attachments, target):
        """Return a handled result or a validated target to submit through the normal turn entry."""
        explicit = not attachments and resume_text(text)
        if self._batch is not None and target is None:
            if enabled and explicit:
                return True, None
            self._batch = None
        if target is not None:
            match = current(saved, target) if enabled else None
            return (None if match else False), match
        if enabled and explicit:
            match, candidates = resume_targets(saved)
            if match is None:
                if self._choice is None:
                    self._choice = Selection("fusion-resume-" + uuid.uuid4().hex, text, candidates)
                return True, None
            self._choice = None
            return None, match
        self._choice = None
        return None, None

    def prompts(self):
        choice = self._choice
        if choice is None:
            return []
        question = ui_text("recovery.choose") if choice.targets else ui_text("recovery.unknown")
        if len(choice.targets) > 1:
            question = ui_text("recovery.multiple", question=question)
        return [
            QuestionPrompt(
                choice.id,
                choice.id,
                (QuestionView(0, ui_text("recovery.original"), question, choice.options(), False),),
                who="Fusion",
                options_only=True,
            )
        ]

    def answer(self, ident, answers, *, send, schedule):
        choice = self._choice
        if choice is None or choice.id != ident:
            return False
        if answers is None:
            self._choice = None
            return True
        options = choice.options()
        if len(answers) != 1 or answers[0] not in options:
            return False
        self._choice = None
        if answers[0] == _RESUME_ALL:
            self._batch = Batch(choice.text, list(choice.targets))
            schedule()
            return True
        return send(choice.text, resume_target=choice.targets[options.index(answers[0])])

    def schedule(self, service):
        batch = self._batch
        if batch is not None:
            asyncio.get_running_loop().call_soon(self._service_if_current, batch, service)

    def _service_if_current(self, batch, service):
        if self._batch is batch:
            service()

    def advance(self, saved, send):
        batch = self._batch
        if batch is not None:
            while self._batch is batch and batch.pending:
                target = current(saved, batch.pending.pop(0))
                if target is not None:
                    if send(batch.text, resume_target=target):
                        return
                    break
            if self._batch is batch:
                self._batch = None


def resume_notice(target: ResumeTarget) -> str:
    return (
        "Continue the original task from its checkpoint. Do not replay tools with unknown effects.\nOriginal task: "
        + (target.label or "简单任务")
    )
