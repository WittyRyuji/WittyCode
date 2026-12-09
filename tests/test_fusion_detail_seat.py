# --------------------------------------------------------------------------
# Info      :   Test fusion detail seat.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-09
# Guide     :   Run with the managed test runner.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import asyncio
import json
from dataclasses import replace

import pytest

from core.fusion.detail_evidence import ReadEvidence
from core.fusion.detail_seat import _query, investigate
from tests.fake_responses import say
from tests.test_fusion_identity_runtime import _fusion


@pytest.mark.parametrize("level,wrong", [("L2", False), ("L3", True)])
def test_production_question_reads_real_file_and_checks_its_own_receipt(tmp_path, level, wrong):
    async def scenario():
        async with _fusion(tmp_path, active=("v3",)) as (main, fake):
            registry = main.active_team.registry
            registry.policy = replace(registry.policy, max_tokens=0, max_calls=3)
            root = main.project
            (root / "inventory.py").write_text("items = 4\n", encoding="utf-8")
            fact = {"path": "inventory.py", "line": 2 if wrong else 1, "fact": "items = 4"}
            fake.script(
                say('{"read":"inventory.py"}'), say(json.dumps({"facts": [fact], "unknown": []}))
            )
            q = {"id": "inventory", "question": "Read inventory.py and report the count."}
            result = await investigate(main, level, q, [])
            assert result["status"] == ("unknown" if wrong else "verified"), result
            assert result["facts"] == ([] if wrong else [fact])
            assert len(fake.requests) == registry.calls == 2
            assert "items = 4" in json.dumps(fake.requests[1]["input"])
            assert not any(req.get("tools") for req in fake.requests)
            registry.policy = replace(registry.policy, max_calls=2)
            assert (await investigate(main, level, q, []))["status"] == "unknown"
            assert len(fake.requests) == 2
            # A context-window hint is not an enforceable ceiling on billed tokens.
            registry.policy = replace(registry.policy, max_calls=0, max_tokens=30000)
            limited = await investigate(main, level, q, [])
            assert limited["status"] == "unknown" and "token bound" in limited["unknown"][0]
            assert len(fake.requests) == registry.calls == 2

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "reply", [{"shell": "echo"}, {"read": "../a.py"}, {"read": "C:/a.py"}, {"read": ".git/config"}]
)
def test_read_boundary_refuses_unknown_operations_and_outside_paths(tmp_path, reply):
    with pytest.raises((ValueError, OSError)):
        _query(tmp_path, reply, ReadEvidence())


def test_listing_and_search_only_locate_evidence(tmp_path):
    root = tmp_path / "work"
    folder = root / "module"
    folder.mkdir(parents=True)
    (root / ".private").mkdir()
    (folder / "inventory.py").write_text("marker = 4", encoding="utf-8")
    ledger = ReadEvidence()
    assert _query(root, {"list": "."}, ledger) == {"entries": ["module"]}
    assert _query(root, {"list": "module"}, ledger) == {"entries": ["inventory.py"]}
    path = "module/inventory.py"
    assert _query(root, {"search": "marker", "path": path}, ledger) == {"matching_lines": [1]}
    fact = {"path": path, "line": 1, "fact": "marker = 4"}
    assert not ledger.verified([fact])
    for blocked in ("..", ".private", "C:/", "module//", "module/../module"):
        with pytest.raises((ValueError, OSError)):
            _query(root, {"list": blocked}, ledger)
    _query(root, {"read": path}, ledger)
    assert ledger.verified([fact]) == [fact]
    private = (folder.resolve(),)
    assert _query(root, {"list": "."}, ledger, private) == {"entries": []}
    for query in ({"list": "module"}, {"read": path}, {"search": "marker", "path": path}):
        with pytest.raises(PermissionError):
            _query(root, query, ledger, private)


def test_only_exact_lines_from_this_request_are_evidence():
    ledger = ReadEvidence()
    ledger.record("src/a.py", 2, "answer = 42")
    candidates = [
        {"path": "src/a.py", "line": 2, "fact": "answer = 42"},
        {"path": "src/a.py", "line": 3, "fact": "answer = 42"},
        {"path": "src/b.py", "line": 2, "fact": "answer = 42"},
        {"path": "src/a.py", "line": 2, "fact": "The answer is 42"},
        {"path": "src/a.py", "line": True, "fact": "answer = 42"},
        {"path": "src/a.py", "line": 2, "fact": "answer = 42"},
    ]
    assert ledger.verified(candidates) == [candidates[0]]
    assert ReadEvidence().verified(candidates) == []


def test_invalid_or_empty_evidence_is_not_accepted():
    ledger = ReadEvidence()
    ledger.record("a", 1, "")
    assert ledger.verified([None, {}, {"path": "a", "line": 1, "fact": ""}]) == []
    assert ledger.verified({}) == []
