# --------------------------------------------------------------------------
# Info      :   Check explicit goal admission, checkpoint receipts and ordered continuation.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Use session entry points and synthetic send receipts, never a live model.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.session.goal import Goal, GoalCheckpoint, GoalRefused, GoalRun
from core.session.messages import DeliveryRejected, DeliveryUncertain
from core.session.turn import TurnStatus


@pytest.mark.parametrize("failure", ["write", "refused", "lost", "receipt"])
def test_goal_dispatch_uses_a_write_ahead_receipt_and_refuses_ambiguous_resume(failure):
    previous = Goal("earlier", 2).to_json()
    record = SimpleNamespace(goal=previous.copy())
    writes = []

    def save():
        writes.append(record.goal.copy())
        return failure != "write" and not (failure == "receipt" and len(writes) == 2)

    store = GoalCheckpoint(record, save)
    goal, run = Goal("new"), GoalRun()

    def backend():
        assert store.raw == {**goal.to_json(), "deliveryUncertain": True}
        if failure == "refused":
            raise DeliveryRejected("declined")
        if failure == "lost":
            raise ConnectionError("no receipt")
        return True

    send = Mock(side_effect=backend)
    uncertain = failure in ("receipt", "lost")
    with pytest.raises(DeliveryUncertain if uncertain else DeliveryRejected):
        run.dispatch(goal, store, send)
    assert run.active is None and send.call_count == (0 if failure == "write" else 1)
    if uncertain:
        with pytest.raises(GoalRefused, match="核对记录"):
            GoalRun().requested("resume", store)
    else:
        assert store.raw == previous


def test_cancellation_invalidates_preparation_and_one_settled_turn_counts_only_once():
    run = GoalRun()
    store = GoalCheckpoint(None, lambda: pytest.fail("no native goal store"))
    with run.preparing() as current:
        assert current() and run.clear(store) and not current()
    run.active = Goal("demo")
    turn = SimpleNamespace(status=TurnStatus.DONE, blocks=[], tools={})
    handle = SimpleNamespace(transcript=SimpleNamespace(turns=[turn]))
    assert run.after_turn(handle, require_receipt=False).prompt
    assert not run.after_turn(handle, require_receipt=False).prompt and run.active.rounds == 1
