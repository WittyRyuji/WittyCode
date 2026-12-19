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

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any
from weakref import WeakSet

from core.error.base import WittyError

from core.prompt.attachment import Attachment
from core.prompt.handoff import Handoff, build_handoff
from core.session.archive.binding import adopt_archive
from core.session.binding.native_handoff import NativeHandoff
from core.session.binding.replacement import Replacement
from core.session.state import startup_failure, SessionState
from core.session.storage.meter import ArchiveMeter
from core.session.view.transcript import Transcript
from core.session.turn.record import Turn
from core.session.meter.token_count import UsageLedger


class SwitchError(WittyError, RuntimeError):
    """The source still owns the conversation; the candidate must not receive a user turn."""


@dataclass(frozen=True)
class Transfer:
    payload: Handoff | None
    window: int
    prior: Sequence[Turn]
    carry: Sequence[Attachment]
    from_model: str
    from_engine: str
    to_model: str
    to_engine: str

    async def finish(
        self, candidate: Any, window_of: Callable[[Any], Awaitable[int]]
    ) -> Handoff | None:
        handoff = self.payload
        if handoff is not None and not self.window and not handoff.summary:
            window = await window_of(candidate)
            if window and candidate.handoff is handoff and candidate.state is SessionState.READY:
                handoff = candidate.handoff = build_handoff(
                    self.prior, window_tokens=window, carry=self.carry
                )
        if handoff is not None and handoff.carried:
            candidate.transcript.add_switch(
                from_model=self.from_model,
                from_engine=self.from_engine,
                to_model=self.to_model,
                to_engine=self.to_engine,
                carried=handoff.carried,
                total=handoff.total,
                size=handoff.size,
                truncated=handoff.truncated,
            )
        return handoff


@dataclass
class _Opening:
    source: Any
    candidate: Any = None

    def attach(self, candidate: Any) -> None:
        if candidate is self.source or (
            self.candidate is not None and candidate is not self.candidate
        ):
            raise SwitchError("session.switch.candidate")
        self.candidate = candidate


class BackendSwitcher:
    """Own uncommitted opens and suppress late events until their handles are released."""

    def __init__(self, close: Callable[[Any], None], *, bound: Callable[[Any], bool]) -> None:
        self._opening: dict[Transcript, _Opening] = {}
        self._retired: WeakSet[Any] = WeakSet()
        self._close = close
        self._bound = bound

    def retired(self, handle: Any) -> bool:
        return handle in self._retired

    def forget(self, handle: Any) -> None:
        self._retired.add(handle)

    def capture(self, handle: Any) -> bool:
        opening = self._opening.get(handle.transcript)
        if opening is None:
            return False
        opening.attach(handle)
        return True

    def _release(self, handle: Any) -> None:
        self.forget(handle)
        self._close(handle)

    async def replace(
        self,
        source: Any,
        ledger: UsageLedger,
        transfer: Transfer,
        *,
        replacement: Replacement,
        open_target: Callable[[Transcript], Awaitable[Any]],
        configure: Callable[[Any, UsageLedger], None],
        window_of: Callable[[Any], Awaitable[int]],
        archive_meter: ArchiveMeter,
        sid: str | None,
    ) -> tuple[Any, Handoff | None, Any]:
        def require_source() -> None:
            if replacement.current() is not source:
                raise SwitchError("session.switch.changed")

        def require_ready(candidate: Any) -> None:
            if self._bound(candidate):
                raise SwitchError("session.switch.owned")
            if candidate.transcript is not draft:
                raise SwitchError("session.switch.record")
            if candidate.state is not SessionState.READY:
                raise startup_failure(candidate, SwitchError, "session.switch.start")
            replacement.validate(candidate)

        require_source()
        if any(opening.source is source for opening in self._opening.values()):
            raise SwitchError("session.switch.busy")
        draft = source.transcript.binding_draft()
        next_ledger = UsageLedger.from_json(ledger.to_json())
        next_ledger.restart()
        opening = self._opening[draft] = _Opening(source)
        try:
            candidate = await open_target(draft)
            opening.attach(candidate)  # before activation, even for silent providers
            require_source()
            require_ready(candidate)
            configure(candidate, next_ledger)
            if candidate.engine != "devin":
                # Its checkpoint records the existing logical sid, not a newly allocated archive.
                adopt_archive(archive_meter, sid, candidate)
            handoff = await transfer.finish(candidate, window_of)
            require_source()
            require_ready(candidate)
            native = (
                NativeHandoff(sid, candidate.session_id)
                if sid is not None and candidate.engine == "devin"
                else None
            )
            saved = await replacement.checkpoint(candidate, next_ledger, handoff, native)
            require_source()
            require_ready(candidate)

            def enter_native() -> None:
                if native is not None:
                    adopt_archive(archive_meter, sid, candidate, handoff=native)

            # The session commits the native entry only inside its final binding guard.
            replacement.publish(candidate, next_ledger, enter_native)
        except BaseException:
            if opening.candidate is not None and not self._bound(opening.candidate):
                self._release(opening.candidate)
            raise
        finally:
            del self._opening[draft]
        self._release(source)
        return candidate, handoff, saved
