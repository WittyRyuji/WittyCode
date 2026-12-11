# --------------------------------------------------------------------------
# Info      :   The conversation's token total: ``Tokens`` and the ledger that sums sessions…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The conversation's token total: ``Tokens`` and the ledger that sums sessions, resumes and engines."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from core.session.meter.token_count import UsageLedger
from core.session.meter.token_count import Tokens


def tokens(i=0, o=0, w=0, r=0) -> Tokens:
    return Tokens(i, o, w, r)


def test_observe_books_without_rendering_and_estimates_never_change_the_ledger():
    ledger = UsageLedger()
    source = SimpleNamespace(
        usage_series=lambda: {"self": tokens(10, 2)},
        usage_model_series=lambda: {"one": ("demo", tokens(10, 2))},
        usage_pending=lambda: tokens(3, 1),
        usage_pending_models=lambda: {"demo": tokens(3, 1)},
    )
    model_id = "native:".__add__
    ledger.observe(source, model_id)
    booked = ledger.to_json()
    assert ledger.total == tokens(10, 2) and ledger.by_model == {"native:demo": 12}
    assert ledger.estimate(source, model_id) == (tokens(13, 3), {"native:demo": 16})
    source.usage_pending = lambda: None
    source.usage_pending_models = lambda: {}
    assert ledger.estimate(source, model_id) == (tokens(10, 2), {"native:demo": 12})
    ledger.observe(source, model_id)
    assert ledger.to_json() == booked


def test_tokens_read_what_each_engine_reports():
    attributes = SimpleNamespace(
        input_tokens=5,
        output_tokens=6,
        cache_creation_tokens=7,
        cache_read_tokens=8,
        thinking_tokens=1,
    )
    assert Tokens.of(attributes) == Tokens(5, 6, 7, 8)
    no_writes = SimpleNamespace(
        input_tokens=1, output_tokens=2, cache_creation_tokens=None, cache_read_tokens=3
    )
    assert Tokens.of(no_writes) == Tokens(1, 2, None, 3), (
        "an engine without cache writes: None, not 0"
    )
    assert Tokens.of(
        {"inputTokens": 1, "outputTokens": 2, "cacheCreationTokens": 3, "cacheReadTokens": 4}
    ) == Tokens(1, 2, 3, 4), "a notification"
    assert Tokens.of({"input": 1, "output": 2, "cacheWrite": None, "cacheRead": 4}) == Tokens(
        1, 2, None, 4
    ), "the page / cache JSON"
    assert Tokens.of(
        SimpleNamespace(
            input_tokens=9, output_tokens=1, cache_creation_tokens=0, cache_read_tokens=2
        )
    ) == Tokens(9, 1, 0, 2)
    for nothing in (
        None,
        {},
        {"inputTokens": "many"},
        {"inputTokens": -3},
        SimpleNamespace(),
        True,
    ):
        assert Tokens.of(nothing) is None, nothing


def test_the_page_json_is_what_usage_json_sends():
    assert Tokens(1, 2, None, 4).to_json() == {
        "input": 1,
        "output": 2,
        "cacheWrite": None,
        "cacheRead": 4,
    }
    assert Tokens.of(Tokens(1, 2, 3, 4).to_json()) == Tokens(1, 2, 3, 4)


def test_total_counts_every_kind_of_token_once():
    assert Tokens(1, 2, 3, 4).total == 10
    assert Tokens(1, 2, None, 4).total == 7


def test_peak_is_the_larger_of_each_counter():
    assert tokens(5, 1, 0, 9).peak(tokens(3, 4, 0, 2)) == tokens(5, 4, 0, 9)
    assert Tokens(1, 1, None, 1).peak(Tokens(1, 1, None, 1)).cache_creation_tokens is None
    assert Tokens(1, 1, None, 1).peak(Tokens(1, 1, 5, 1)).cache_creation_tokens == 5
    assert tokens(1).peak(None) == tokens(1)


def test_since_is_what_was_added_and_none_when_a_counter_went_down():
    assert tokens(10, 20, 5, 100).since(tokens(4, 5, 5, 40)) == tokens(6, 15, 0, 60)
    assert tokens(3).since(tokens(4)) is None
    assert tokens(0, 0, 1, 0).since(tokens(0, 0, 2, 0)) is None, "cache writes count too"
    assert Tokens(5, 5, None, 5).since(Tokens(1, 1, None, 1)) == Tokens(4, 4, None, 4)


def test_a_series_adds_only_what_is_new_each_time():
    ledger = UsageLedger()
    assert ledger.feed({"self": tokens(100, 10)}) is True
    assert ledger.total == tokens(100, 10)
    assert ledger.feed({"self": tokens(100, 10)}) is False, "the same figure again adds nothing"
    ledger.feed({"self": tokens(150, 40)})
    assert ledger.total == tokens(150, 40), "100 + 50, 10 + 30"


def test_a_session_that_goes_on_after_a_restart_adds_only_the_part_after_the_cache():
    """The cache says: total 150/40, the engine had counted 150/40. The engine (resumed) now says 180/50."""
    ledger = UsageLedger(tokens(150, 40), {"self": tokens(150, 40)})
    ledger.feed({"self": tokens(180, 50)})
    assert ledger.total == tokens(180, 50)


def test_use_elsewhere_since_the_cache_is_added_too():
    """The cached copy is old: the session was used in the engine's own app meanwhile (the engine's total includes that)."""
    ledger = UsageLedger(tokens(100, 10), {"self": tokens(100, 10)})
    ledger.feed({"self": tokens(900, 90)})
    assert ledger.total == tokens(900, 90)


def test_a_session_nobody_cached_starts_from_what_the_engine_says():
    ledger = UsageLedger()
    ledger.feed({"self": tokens(700, 70, 5, 7000)})
    assert ledger.total == tokens(700, 70, 5, 7000)


def test_an_engine_change_keeps_the_total_and_counts_the_new_session_from_its_own_zero():
    ledger = UsageLedger()
    ledger.feed({"self": tokens(1000, 100, 0, 5000)})  # the own loop
    ledger.restart()
    ledger.feed({"self": Tokens(300, 30, None, 200)})  # Devin, a new session
    assert ledger.total == Tokens(1300, 130, 0, 5200)
    ledger.feed({"self": Tokens(400, 50, None, 900)})
    assert ledger.total == Tokens(1400, 150, 0, 5900)


def test_a_counter_that_went_down_is_a_series_starting_over_not_a_negative_number():
    ledger = UsageLedger()
    ledger.feed({"self": tokens(1000, 100)})
    ledger.feed({"self": tokens(10, 1)})
    assert ledger.total == tokens(1010, 101)


def test_sub_agents_are_series_of_their_own():
    ledger = UsageLedger()
    ledger.feed({"self": tokens(100), "agent:a1": tokens(40)})
    ledger.feed({"self": tokens(110), "agent:a1": tokens(70), "agent:a2": tokens(5)})
    assert ledger.total == tokens(185)
    ledger.feed(
        {"self": tokens(110)}
    )  # (after a restart the sub-agents are not shown again: nothing is taken away)
    assert ledger.total == tokens(185)


def test_the_ledger_survives_the_cache():
    ledger = UsageLedger()
    ledger.feed({"self": Tokens(7, 8, None, 9), "agent:x": tokens(1)})
    back = UsageLedger.from_json(ledger.to_json())
    assert back == ledger
    for broken in (None, "x", {"total": "many", "seen": 3}, {"seen": {"self": {"input": "a"}}}):
        assert UsageLedger.from_json(broken) == UsageLedger(), broken


def test_model_breakdown_has_its_own_stable_series_and_does_not_change_the_total():
    ledger = UsageLedger()
    ledger.feed({"self": tokens(100, 10, 0, 90)})
    ledger.feed_models(
        {
            "model:a": ("chatgpt:a", tokens(40, 5, 0, 55)),
            "model:b": ("chatgpt:b", tokens(60, 5, 0, 35)),
        }
    )
    assert ledger.by_model == {"chatgpt:a": 100, "chatgpt:b": 100}
    ledger.feed_models({"model:a": ("chatgpt:a", tokens(40, 5, 0, 55))})
    assert ledger.by_model["chatgpt:a"] == 100 and ledger.total.total == 200
    ledger.restart()
    ledger.feed_models({"turn:t1": ("devin:c", tokens(25))})
    assert ledger.by_model == {"chatgpt:a": 100, "chatgpt:b": 100, "devin:c": 25}
    assert UsageLedger.from_json(ledger.to_json()) == ledger


def test_malformed_model_counters_are_ignored_without_breaking_the_legacy_total():
    ledger = UsageLedger.from_json(
        {
            "total": tokens(100).to_json(),
            "byModel": {"a": float("inf"), "b": float("nan"), "c": -1, "d": True},
            "modelSeen": "bad",
        }
    )
    assert ledger.by_model == {} and ledger.model_seen == {} and ledger.total.total == 100


def test_legacy_totals_are_not_guessed_to_belong_to_the_current_model():
    ledger = UsageLedger.from_json(
        {"total": tokens(100).to_json(), "seen": {"self": tokens(100).to_json()}}
    )
    assert ledger.by_model == {}
    ledger.feed({"self": tokens(120)})
    ledger.feed_models({"model:a": ("chatgpt:a", tokens(20))})
    assert ledger.total.total == 120 and ledger.by_model == {"chatgpt:a": 20}


@pytest.mark.parametrize("series", [{}, {"self": tokens()}])
def test_a_ledger_with_nothing_to_say_has_no_total_or_a_zero_one(series):
    ledger = UsageLedger()
    ledger.feed(series)
    assert ledger.total in (None, tokens())
