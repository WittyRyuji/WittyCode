# --------------------------------------------------------------------------
# Info      :   Facts and replay-safe judgement for a single Fusion expert.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-19
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Facts and replay-safe judgement for a single Fusion expert."""

import json
from dataclasses import replace

import pytest

from core.fusion.budget.watch import (
    CONFIDENCE,
    REPEAT_LIMIT,
    STALL_ROUNDS,
    TARGET_RATE,
    Event,
    Watch,
    agreed,
    judgement,
    judgement_prompt,
    parse_verdict,
    precondition,
    replay,
)

READ = Event("read_file", "read-call", "read-result", "read")
FAILED = replace(READ, error="missing input")
YES = '{"stuck": true, "confidence": 0.9}'


def test_watch_repeat_requires_consecutive_equal_calls_and_results_and_reports_once():
    assert REPEAT_LIMIT == 3
    watch = Watch()
    for event in (
        READ,
        READ,
        replace(READ, result="new-result"),
        READ,
        READ,
        replace(READ, name="different_tool"),
        READ,
        READ,
        replace(READ, call="new-call"),
    ):
        assert watch.observe(event) is None
    for _ in range(REPEAT_LIMIT - 1):
        assert watch.observe(READ) is None
    report = watch.observe(READ)
    assert (report.kind, report.category) == ("repeat", "fact")
    assert watch.observe(READ) is None
    for _ in range(REPEAT_LIMIT):
        assert watch.observe(FAILED) is None
    for _ in range(REPEAT_LIMIT):
        assert watch.observe(replace(FAILED, result="failure")) is None


def test_precondition_requires_only_the_last_rounds_to_be_unchanged_with_one_error():
    assert STALL_ROUNDS == 4
    stuck = [FAILED] * STALL_ROUNDS
    assert not precondition([])
    assert not precondition(stuck[:-1])
    assert not precondition(stuck, rounds=0)
    assert not precondition(stuck, rounds=-1)
    assert precondition([FAILED], rounds=1)
    assert precondition([replace(READ, changed=True), *stuck])
    assert not precondition([READ] * STALL_ROUNDS)
    assert not precondition([*stuck[:-1], replace(FAILED, error="different error")])
    assert not precondition([*stuck[:-1], replace(FAILED, changed=True)])
    assert not precondition([*stuck[:-1], replace(FAILED, written=("changed.txt",))])


def test_prompt_shows_only_task_and_selected_call_metadata():
    event = Event(
        "read_file", "call-digest", "result-digest", "read", ("private.txt",), "missing", True
    )
    events = [replace(event, name=f"tool-{i}") for i in range(15)]
    prompt = judgement_prompt("Check the input.", events)
    evidence = json.loads(prompt.split("\n", 1)[1])
    assert evidence == {
        "task": "Check the input.",
        "calls": [
            {"name": f"tool-{i}", "kind": "read", "error": "missing", "changed": True}
            for i in range(3, 15)
        ],
    }
    for absent in ("call-digest", "result-digest", "private.txt", "1234"):
        assert absent not in prompt
    assert len(json.loads(judgement_prompt("", events, last=2).split("\n", 1)[1])["calls"]) == 2
    assert json.loads(judgement_prompt("", events, last=0).split("\n", 1)[1])["calls"] == []


@pytest.mark.parametrize(
    "text, expected",
    [
        (YES, (True, 0.9)),
        (' {"confidence": 0, "stuck": false} ', (False, 0.0)),
        ('{"stuck": true, "confidence": 1}', (True, 1.0)),
    ],
)
def test_parse_verdict_accepts_one_strict_object(text, expected):
    assert parse_verdict(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "",
        None,
        "null",
        "[]",
        "{}",
        YES + "\n",
        YES + " extra",
        "```json\n" + YES + "\n```",
        '{"stuck": true,\n"confidence": 0.9}',
        '{"stuck": 1, "confidence": 0.9}',
        '{"stuck": true, "confidence": true}',
        '{"stuck": true, "confidence": "0.9"}',
        '{"stuck": true, "confidence": -0.01}',
        '{"stuck": true, "confidence": 1.01}',
        '{"stuck": true, "confidence": NaN}',
        '{"stuck": true, "confidence": Infinity}',
        '{"stuck": true, "confidence": 1e999}',
        '{"stuck": true, "confidence": 0.9, "why": "loop"}',
        '{"stuck": true, "confidence": 1.00000000000000000001}',
        '{"stuck": true, "confidence": -1e-999}',
        '{"stuck": false, "stuck": true, "confidence": 0.9}',
    ],
)
def test_parse_verdict_rejects_bad_or_ambiguous_answers(text):
    assert parse_verdict(text) is None


def test_agreement_requires_two_affirmative_verdicts_at_threshold():
    assert CONFIDENCE == 0.9
    assert agreed((True, CONFIDENCE), (True, 1.0))
    assert not agreed((True, 0.89), (True, 1.0))
    assert not agreed((True, 1.0), (False, 1.0))
    assert not agreed(None, (True, 1.0))
    assert not agreed((True, 1.0), None)
    assert agreed((True, 0.5), (True, 0.5), threshold=0.5)


@pytest.mark.parametrize(
    "answers, reported",
    [
        ((YES, YES), True),
        ((YES, '{"stuck": true, "confidence": 0.89}'), False),
        ((YES, '{"stuck": false, "confidence": 1}'), False),
        (("bad", YES), False),
    ],
)
def test_judgement_asks_exactly_twice_only_after_precondition(answers, reported):
    prompts = []

    def ask(prompt):
        prompts.append(prompt)
        return answers[len(prompts) - 1]

    assert judgement("Fix the input.", [FAILED] * (STALL_ROUNDS - 1), ask) is None
    assert prompts == []
    watch = Watch()
    for event in [FAILED] * STALL_ROUNDS:
        report = watch.observe(event)
        assert report is None or report.category == "fact"
    report = judgement("Fix the input.", [FAILED] * STALL_ROUNDS, ask)
    assert len(prompts) == 2 and prompts[0] == prompts[1]
    if reported:
        assert (report.kind, report.category) == ("stuck", "judgement")
    else:
        assert report is None
