# --------------------------------------------------------------------------
# Info      :   Check candidate ownership and commit boundaries without a desktop or real provider.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Open notices are provisional; only a durable and still-current binding is published.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from core.harness.switcher import BackendSwitcher, SwitchError, Transfer
from core.session.archive.store import SessionArchive
from core.session.binding.native_handoff import NativeHandoff
from core.session.archive.manifest import ArchiveError
from core.session.state import SessionState
from core.session.storage.meter import ArchiveMeter
from core.session.view.transcript import Transcript
from core.session.meter.token_count import UsageLedger


def test_committed_opening_keeps_tool_lookups_but_an_unrelated_draft_cannot_publish():
    live = Transcript()
    draft = live.binding_draft()
    turn = draft.start_turn("synthetic")
    item = draft.ensure_tool(turn, "read-1", "Read")
    assert live.item(item.id) is None and not live.turns
    with pytest.raises(ValueError):
        live.adopt_binding_draft(Transcript(), "other")
    live.adopt_binding_draft(draft, "replacement")
    assert live.turns == [turn] and live.item(item.id) is item and live.model == "replacement"


class Handle:
    engine = "devin"
    state = SessionState.READY
    last_error = "disconnected"

    def __init__(self, transcript, session_id):
        self.transcript, self.session_id = transcript, session_id


def test_reentering_the_same_native_id_needs_its_own_handoff_evidence(tmp_path):
    meter = ArchiveMeter(tmp_path / "session")
    archive = SessionArchive.create(meter.root, meter=meter)
    first, second = (NativeHandoff(archive.sid, "saved") for _ in range(2))
    row = "dv:saved"
    for proposal, pending in ((first, second), (second, first)):
        archive.enter("devin", "devin", "saved", handoff=proposal.receipt)
        NativeHandoff.require_entry(meter.root, row, proposal.evidence())
        with pytest.raises(ArchiveError):
            NativeHandoff.require_entry(meter.root, row, pending.evidence())
        with pytest.raises(ArchiveError):
            NativeHandoff.require_entry(meter.root, "dv:different", proposal.evidence())
    assert len(archive.timeline()) == 2


@pytest.mark.parametrize(
    "outcome",
    ["success", "open", "configure", "cancel", "stale", "disconnect", "already-owned", "identity"],
)
def test_switch_does_not_publish_or_adopt_a_failed_candidate(tmp_path, outcome):
    async def scenario():
        meter = ArchiveMeter(tmp_path / "session")
        archive = SessionArchive.create(meter.root, meter=meter)
        first = archive.enter("devin", "devin", "first")
        source = Handle(Transcript(), "first")
        current = source
        released, candidates, saved, published = [], [], [], []
        switcher = BackendSwitcher(
            released.append,
            bound=lambda handle: outcome == "already-owned" and handle in candidates,
        )

        async def open_target(draft):
            candidate = Handle(draft, "second")
            candidates.append(candidate)
            if outcome != "configure":  # Some providers do not notify listeners while opening.
                assert switcher.capture(candidate)
            if outcome == "open":
                raise OSError("after the opening notice")
            return candidate

        def configure(candidate, ledger):
            if outcome == "configure":
                raise ValueError("activation refused")

        async def checkpoint(candidate, ledger, handoff, native):
            nonlocal current
            assert native.sid == archive.sid and native.native == candidate.session_id
            assert candidate.transcript is not source.transcript
            assert SessionArchive.open(meter.root, archive.sid).current() == first
            saved.append(candidate)
            if outcome == "cancel":
                raise asyncio.CancelledError
            if outcome == "stale":
                current = None
            if outcome == "disconnect":
                candidate.state = SessionState.DEAD
            return "checkpoint"

        def publish(candidate, ledger, enter_native):
            nonlocal current
            assert current is source and saved == [candidate]
            if outcome == "identity":
                raise OSError("binding persistence failed")
            enter_native()
            published.append(candidate)
            current = candidate

        async def no_window(candidate):
            pytest.fail("an empty handoff needs no provider request")

        switch = switcher.replace(
            source,
            UsageLedger(),
            Transfer(None, 0, (), (), "before", "A", "after", "B"),
            replacement=SimpleNamespace(
                current=lambda: current,
                validate=lambda _: None,
                checkpoint=checkpoint,
                publish=publish,
            ),
            open_target=open_target,
            configure=configure,
            window_of=no_window,
            archive_meter=meter,
            sid=archive.sid,
        )
        if outcome == "success":
            candidate, payload, receipt = await switch
            assert published == [candidate] and payload is None and receipt == "checkpoint"
            assert (
                released == [source]
                and switcher.retired(source)
                and not switcher.retired(candidate)
            )
            assert SessionArchive.open(meter.root, archive.sid).current().native_id == "second"
        else:
            expected = {
                "open": OSError,
                "identity": OSError,
                "configure": ValueError,
                "cancel": asyncio.CancelledError,
            }.get(outcome, SwitchError)
            with pytest.raises(expected):
                await switch
            assert not published and len(candidates) == 1 and not switcher.retired(source)
            if outcome == "already-owned":
                assert not saved and not released and not switcher.retired(candidates[0])
            else:
                assert released == candidates and switcher.retired(candidates[0])
            assert SessionArchive.open(meter.root, archive.sid).current() == first
        assert not switcher.capture(candidates[0])

    asyncio.run(scenario())
