# --------------------------------------------------------------------------
# Info      :   Session input rollback and late output are scoped to the exact submitted turn.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Exercise real record mutations with a synthetic transport and write boundary.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import asyncio
from types import SimpleNamespace

import pytest

from core.session.turn.attempt import AttemptRecord
from core.session.record.saved import SavedSession
from core.session.record.store import FIRST_PROMPT
from core.harness.checkpoint import TurnDispatch


def test_a_reused_log_offset_does_not_let_the_old_attempt_settle_or_remove_a_record():
    saved = SavedSession(id="demo", project="demo")
    old = AttemptRecord(saved)
    old.append({"role": "user"}, model="one")
    assert old.retract(written=False)
    new = AttemptRecord(saved)
    new.append({"role": "user"}, model="two")
    assert old.start == new.start == 0
    old.finish("failed")
    assert not old.retract(written=True, unsent=True) and new.entry.status == "running"
    new.finish("interrupted")
    assert new.current and new.entry.status == "interrupted"


@pytest.mark.parametrize("already_saved", [False, True])
@pytest.mark.parametrize("refused", [False, True])
def test_unknown_delivery_keeps_the_input_but_explicit_refusal_may_retract_it(
    already_saved, refused
):
    saved = SavedSession(id="demo", project="demo")
    events = []
    writer = SimpleNamespace(written=already_saved, flush=lambda: None)

    def write(*, required):
        assert required and saved.origin[FIRST_PROMPT]
        writer.written = True
        events.append("checkpoint")

    writer.now = write
    dispatch = TurnDispatch(
        saved,
        writer,
        current=lambda: True,
        discard_first=lambda sid: events.append("discard"),
        publish=lambda: events.append("publish"),
    )

    async def fail(_):
        assert writer.written
        raise OSError("disconnected")
        yield

    async def run():
        async for _ in dispatch.stream(
            {}, open_stream=fail, before_send=lambda: None, refused=lambda *a, **k: refused
        ):
            pytest.fail("unexpected response")

    with pytest.raises(OSError):
        asyncio.run(run())
    assert dispatch.retained is (not refused)
    assert ("discard" in events) is (refused and not already_saved)
    assert FIRST_PROMPT not in saved.origin


def test_a_late_stream_cannot_consume_a_new_turns_receipt():
    saved = SavedSession(id="demo", project="demo")
    current = True
    writer = SimpleNamespace(written=True)
    dispatch = TurnDispatch(
        saved,
        writer,
        current=lambda: current,
        discard_first=lambda _: pytest.fail(),
        publish=lambda: pytest.fail(),
    )

    async def late(_):
        nonlocal current
        current = False
        saved.origin[FIRST_PROMPT] = True
        yield object()

    async def run():
        async for _ in dispatch.stream(
            {}, open_stream=late, before_send=lambda: None, refused=lambda *a, **k: True
        ):
            pytest.fail("stale response")

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(run())
    assert saved.origin[FIRST_PROMPT] and not dispatch.retained
