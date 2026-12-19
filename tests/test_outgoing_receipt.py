# --------------------------------------------------------------------------
# Info      :   Model input and its one-time context are bound to the submitted turn.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Verify failure, substitution, and stale follow-up delivery without a model.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from unittest.mock import Mock

from core.prompt.handoff import Handoff
from core.prompt.outgoing import assemble
from core.session.input.receipt import InputReceipt
from core.session.input.steering import LiveSteers
from core.session.view.transcript import Transcript


def test_only_a_matching_turn_consumes_the_exact_outgoing_context():
    receipt, owner, next_turn = InputReceipt(), object(), object()
    handoff = Handoff("previous: ", 1, 1, 10, False)
    later = Handoff("unrelated: ", 1, 1, 10, False)
    payload = assemble("current", (), handoff=handoff, preface="note", hook="hook", recalled={"a"})
    assert payload.text.startswith("previous: current\n\n<wittycode-context>")
    assert payload.carried == (1, False) and not payload.attachments
    recalled = set()

    def settle(turn, ok, pending=handoff, note="note"):
        return receipt.settle(turn, consumed=ok, handoff=pending, preface=note, recalled=recalled)

    receipt.bind(owner, payload)
    assert settle(next_turn, True) == (handoff, "note") and not recalled
    assert settle(owner, False) == (handoff, "note") and not recalled
    receipt.bind(next_turn, payload)
    assert settle(next_turn, True, later, "new note") == (later, "new note") and recalled == {"a"}
    assert settle(next_turn, True) == (handoff, "note")  # already settled


def test_steering_cannot_be_adopted_by_another_turn_and_returns_in_order():
    queue, log = LiveSteers(), Transcript()
    turn = log.start_turn("demo")
    for text in ("first", "second"):
        block = log.add_steer(turn, text, (), pending=True)
        queue.offer(turn, block, {"text": text})
    assert not queue.take(object()) and not queue.release(object(), Mock())
    assert queue.release(turn, log)
    assert queue.returned() == [("first", ()), ("second", ())]
    assert not queue.returned() and not queue.take(turn)
