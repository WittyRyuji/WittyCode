# --------------------------------------------------------------------------
# Info      :   Own follow-up messages until the matching live execution accepts them.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Unconsumed input returns once, with its original attachments and ordering.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from core.prompt.attachment import DEFAULT_PROMPT
from core.session.state import SteerOutcome
from core.session.turn.record import TurnStatus


@dataclass(frozen=True, slots=True)
class Steer:
    """Something the user said while the turn ran, to be given to the model at its next step."""

    text: str
    images: tuple[str, ...] = ()
    ref: Any = None
    """The caller's handle on it (the block in the page)."""
    item: dict[str, Any] | None = None
    """The message as an item, when the caller built it (with files and pictures); else made from ``text`` and ``images``."""


class LiveSteers:
    def __init__(self):
        self._turn = None
        self._waiting = []
        self._returned = []

    @property
    def pending(self):
        return tuple(self._waiting)

    def offer(self, turn, block, item):
        if self._turn is not None and self._turn is not turn:
            raise ValueError("An earlier turn still owns pending follow-up messages")
        self._turn = turn
        self._waiting.append(Steer(block.text, (), block, item))

    def take(self, turn):
        if turn is not self._turn:
            return []
        taken, self._waiting = self._waiting, []
        self._turn = None
        return taken

    def release(self, turn, transcript):
        pending = self.take(turn)
        for steer in pending:
            self.return_input(turn, steer, transcript)
        return bool(pending)

    def return_input(self, turn, steer, transcript):
        block = steer.ref
        transcript.remove_steer(turn, block)
        self._returned.append((block.text, tuple(block.attachments)))

    def returned(self):
        taken, self._returned = self._returned, []
        return taken

    def submit(self, turn, text, attachments, *, transcript, encode, changed, retractable=False):
        text = text.strip()
        attachments = tuple(attachments)
        if attachments and not text:
            text = DEFAULT_PROMPT
        if turn is None or turn.status is not TurnStatus.RUNNING:
            return SteerOutcome(False, over=True)
        if not text:
            return SteerOutcome(False, reason="steer.empty")
        if turn.stopping:
            return SteerOutcome(False, reason="steer.stopping")
        try:
            item = encode(text, attachments)
        except ValueError:
            return SteerOutcome(
                False, reason="steer.attachment", params={"count": len(attachments)}
            )
        block = transcript.add_steer(turn, text, attachments, pending=True, retractable=retractable)
        self.offer(turn, block, item)
        changed()
        return SteerOutcome(True)
