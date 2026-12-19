# --------------------------------------------------------------------------
# Info      :   Consume only the context actually delivered by a matching, completed turn.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Failed or late settlements cannot discard newer handoffs or unused prefaces.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from core.prompt.outgoing import Outgoing


class InputReceipt:
    def __init__(self):
        self._turn = None
        self._outgoing: Outgoing | None = None

    def bind(self, turn, outgoing: Outgoing):
        self._turn, self._outgoing = turn, outgoing

    def settle(self, turn, *, consumed, handoff, preface, recalled):
        value = self._outgoing
        if turn is self._turn and value is not None:
            self._turn = self._outgoing = None
            if consumed:
                if handoff is value.handoff:
                    handoff = None
                if preface == value.preface:
                    preface = ""
                recalled.update(value.recalled)
        return handoff, preface
