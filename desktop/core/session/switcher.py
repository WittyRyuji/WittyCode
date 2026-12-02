# --------------------------------------------------------------------------
# Info      :   Keep an existing Session binding until its replacement is ready.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Do durable work before committing; retire the old handle afterward.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Prepare a replacement without publishing candidate state to the live session."""

from __future__ import annotations

from collections.abc import Callable
from typing import Generic, TypeVar

from desktop.core.session.usage import UsageLedger
from desktop.core.transcript import Transcript

_Binding = TypeVar("_Binding")


class BindingSwitch(Generic[_Binding]):
    """Own detached transcript and ledger state until the caller commits its candidate."""

    def __init__(self, old: _Binding, transcript: Transcript, ledger: UsageLedger) -> None:
        """Keep candidate open notices and failures out of the live transcript."""

        self.old = old
        self.original = transcript
        self.transcript = transcript.binding_draft()
        self.ledger = UsageLedger.from_json(ledger.to_json())
        self.ledger.restart()
        self.candidate: _Binding | None = None
        self._committed = False

    def attach(self, controller: _Binding) -> None:
        """Capture the provider handle once, even if it subsequently fails to open."""

        if self.candidate is not None and controller is not self.candidate:
            raise RuntimeError("Replacement already has a candidate")
        self.candidate = controller

    def commit(self, current: _Binding, publish: Callable[[_Binding], None]) -> None:
        """Publish synchronously only if the source still owns the session."""

        if current is not self.old or self.candidate is None or self._committed:
            raise RuntimeError("Session binding changed before commit")
        publish(self.candidate)
        self._committed = True
