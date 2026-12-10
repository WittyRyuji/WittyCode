# --------------------------------------------------------------------------
# Info      :   Exercise turn-local detail scheduling with an injected seat and no production seat.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-09
# Guide     :   Run with the managed test runner.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Exercise turn-local detail scheduling with an injected seat and no production seat."""

import asyncio
import sys
from collections import Counter

import pytest

from core.fusion.discussion.detail_dispatch import DetailDispatch


@pytest.fixture(autouse=True)
def _no_production_seat(monkeypatch):
    monkeypatch.setitem(sys.modules, "core.fusion.discussion.detail_seat", None)


def _question(qid, *deps, level="L2", text=None):
    return {"id": qid, "question": text or f"Check {qid}", "level": level, "deps": list(deps)}


def _fact(path, line=1, text="answer = 42"):
    return {"path": path, "line": line, "fact": text}


def _verified(qid, *facts):
    return {
        "question_id": qid,
        "status": "verified",
        "facts": list(facts) or [_fact(f"src/{qid}.py")],
        "unknown": [],
    }


def _unknown(qid):
    return {"question_id": qid, "status": "unknown", "facts": [], "unknown": ["Not found."]}


def _run(scenario):
    asyncio.run(asyncio.wait_for(scenario(), timeout=5))


async def _start(dispatch, questions):
    entered = asyncio.Event()

    async def call():
        entered.set()
        return await dispatch.run(questions)

    task = asyncio.create_task(call())
    await entered.wait()  # run has registered its work before its first suspension.
    return task


def test_independent_questions_overlap_and_child_awaits_only_direct_dependencies():
    async def scenario():
        main = object()
        started = asyncio.Queue()
        gates = {qid: asyncio.Event() for qid in ("a", "b", "unrelated")}

        async def seat(owner, level, question, deps):
            qid = question["id"]
            started.put_nowait((owner, level, question, deps))
            if qid in gates:
                await gates[qid].wait()
            return _verified(qid)

        dispatch = DetailDispatch(main, investigate=seat)
        batch = [
            _question("child", "b", "a", "a", level="L3"),
            _question("unrelated"),
            _question("b"),
            _question("a"),
        ]
        running = await _start(dispatch, batch)
        roots = [await started.get() for _ in gates]
        assert {question["id"] for _, _, question, _ in roots} == set(gates)
        for owner, level, _, deps in roots:
            assert owner is main and level == "L2" and deps == []
        gates["b"].set()
        assert (await dispatch.run([_question("b")]))["ready"]
        assert started.empty()
        gates["a"].set()
        owner, level, question, deps = await started.get()
        assert owner is main and level == "L3"
        assert question == _question("child", "a", "b", level="L3")
        assert deps == [_verified("a"), _verified("b")]
        assert not running.done()
        gates["unrelated"].set()
        assert await running == {
            "ready": True,
            "receipts": [_verified(question["id"]) for question in batch],
        }
        leaf = _question("leaf", "child")
        assert (await dispatch.run([leaf, *batch]))["ready"]
        assert started.get_nowait() == (main, "L2", leaf, [_verified("child")])
        assert started.empty()

    _run(scenario)


def test_duplicate_inflight_and_cached_requests_share_work_but_not_mutable_receipts():
    async def scenario():
        started = asyncio.Event()
        release = asyncio.Event()
        calls = []

        async def seat(_main, _level, question, _deps):
            calls.append(question["id"])
            started.set()
            await release.wait()
            return _verified(question["id"])

        dispatch = DetailDispatch(object(), investigate=seat)
        same = _question("same")
        first = await _start(dispatch, [same, dict(same)])
        await started.wait()
        duplicate = await _start(dispatch, [same])
        assert await dispatch.run([_question("new"), _question("same", level="L3")]) == {
            "ready": False,
            "receipts": [],
        }
        release.set()
        first_result, duplicate_result = await asyncio.gather(first, duplicate)
        assert first_result == duplicate_result == {"ready": True, "receipts": [_verified("same")]}
        first_result["receipts"][0]["facts"][0]["fact"] = "modified by caller"
        assert await dispatch.run([same]) == duplicate_result
        assert calls == ["same"]
        # The rejected batch also did not reserve its otherwise valid new id.
        assert (await dispatch.run([_question("new", level="L3")]))["ready"]

    _run(scenario)


@pytest.mark.parametrize(
    "bad",
    [
        [],
        [_question("a", "missing")],
        [_question("a", "b"), _question("b", "a")],
        [_question("a"), _question("a", text="A different question")],
        [_question("a", level="L1")],
    ],
    ids=["empty", "missing-dependency", "cycle", "duplicate-conflict", "invalid-level"],
)
def test_invalid_batches_do_not_start_or_reserve_work(bad):
    async def scenario():
        calls = []

        async def seat(_main, _level, question, _deps):
            calls.append(question["id"])
            return _verified(question["id"])

        dispatch = DetailDispatch(object(), investigate=seat)
        assert await dispatch.run(bad) == {"ready": False, "receipts": []}
        assert calls == []
        assert (await dispatch.run([_question("a", level="L3")]))["ready"]
        assert calls == ["a"]

    _run(scenario)


def test_follow_up_only_checks_gaps_once():
    async def scenario():
        calls = Counter()

        async def seat(_main, _level, question, _deps):
            qid = question["id"]
            calls[qid] += 1
            if qid == "missing" or (qid == "recovers" and calls[qid] == 1):
                return _unknown(qid)
            return _verified(qid)

        dispatch = DetailDispatch(object(), investigate=seat)
        batch = [_question(qid) for qid in ("known", "recovers", "missing")]
        first = await dispatch.run(batch)
        assert first["ready"] is False
        assert [receipt["status"] for receipt in first["receipts"]] == [
            "verified",
            "unknown",
            "unknown",
        ]
        second = await dispatch.run(batch)
        assert second["ready"] is False
        assert second["receipts"][:2] == [_verified("known"), _verified("recovers")]
        assert second["receipts"][2]["status"] == "unknown"
        for _ in range(3):
            assert await dispatch.run(batch) == second
        assert calls == {"known": 1, "recovers": 2, "missing": 2}

    _run(scenario)


def test_dependency_retry_is_not_spent_while_unknown_parent_is_pinned():
    async def scenario():
        release = asyncio.Event()
        calls = Counter()
        seen = []

        async def seat(_main, _level, question, deps):
            qid = question["id"]
            calls[qid] += 1
            if qid == "parent" and calls[qid] == 1:
                return _unknown(qid)
            if qid == "slow":
                await release.wait()
            if qid == "child":
                seen.extend(deps)
            return _verified(qid)

        dispatch = DetailDispatch(object(), investigate=seat)
        parent = _question("parent")
        holding = await _start(dispatch, [parent, _question("slow")])
        batch = [_question("child", "parent"), parent]
        first = await dispatch.run(batch)
        assert first["ready"] is False
        assert "Dependency parent is not verified." in first["receipts"][0]["unknown"]
        assert await dispatch.run(batch) == first
        assert calls["child"] == calls["parent"] == 1
        release.set()
        assert not (await holding)["ready"]
        assert await dispatch.run(batch) == {
            "ready": True,
            "receipts": [_verified("child"), _verified("parent")],
        }
        assert [receipt["status"] for receipt in seen] == ["unknown", "verified"]
        assert calls == {"child": 2, "parent": 2, "slow": 1}

    _run(scenario)


def test_cancelled_child_can_be_rejoined_while_its_shared_parent_is_pending():
    async def scenario():
        parent_entered = asyncio.Event()
        release = asyncio.Event()
        calls = []

        async def seat(_main, _level, question, _deps):
            qid = question["id"]
            calls.append(qid)
            if qid == "parent":
                parent_entered.set()
                await release.wait()
            return _verified(qid)

        dispatch = DetailDispatch(object(), investigate=seat)
        parent = _question("parent")
        batch = [parent, _question("child", "parent")]
        abandoned = await _start(dispatch, batch)
        await parent_entered.wait()
        survivor = await _start(dispatch, [parent])
        abandoned.cancel()
        with pytest.raises(asyncio.CancelledError):
            await abandoned
        assert calls == ["parent"]
        rejoined = await _start(dispatch, batch)
        release.set()
        shared, retried = await asyncio.gather(survivor, rejoined)
        assert shared == {"ready": True, "receipts": [_verified("parent")]}
        assert retried == {"ready": True, "receipts": [_verified("parent"), _verified("child")]}
        assert calls == ["parent", "child"]

    _run(scenario)


@pytest.mark.parametrize("cleanup_fails", [False, True], ids=["late-evidence", "late-error"])
def test_stop_cancels_and_drains_work_without_publishing_late_evidence(cleanup_fails):
    async def scenario():
        entered = asyncio.Event()
        cancelled = asyncio.Event()
        release_cleanup = asyncio.Event()
        calls = []

        async def seat(_main, _level, question, _deps):
            qid = question["id"]
            calls.append(qid)
            entered.set()
            try:
                await asyncio.Future()
            except asyncio.CancelledError:
                cancelled.set()
                await release_cleanup.wait()
                if cleanup_fails:
                    raise RuntimeError("failure during cancellation")
                return _verified(qid)

        dispatch = DetailDispatch(object(), investigate=seat)
        running = await _start(dispatch, [_question("parent"), _question("child", "parent")])
        try:
            await entered.wait()
            dispatch.stop()
            await cancelled.wait()
            dispatch.stop()
            assert not running.done()
            assert await dispatch.run([_question("new")]) == {"ready": False, "receipts": []}
        finally:
            release_cleanup.set()
        cancelled_receipts = [
            {
                "question_id": qid,
                "status": "unknown",
                "facts": [],
                "unknown": ["Detail investigation was cancelled."],
            }
            for qid in ("parent", "child")
        ]
        assert await running == {"ready": False, "receipts": cancelled_receipts}
        assert calls == ["parent"]

    _run(scenario)


def test_conflict_invalidates_cached_evidence_and_dependents_but_is_turn_local():
    async def scenario():
        main = object()
        shared = _fact("src/shared.py", 7)
        contradictory = _fact("src/shared.py", 7, "answer = 84")
        unopposed = _fact("src/other.py", 2)

        async def seat(_main, _level, question, _deps):
            qid = question["id"]
            if qid == "source":
                excerpt = shared if question["question"] == "Check source" else contradictory
                return _verified(qid, excerpt)
            if qid == "opponent":
                return _verified(qid, contradictory, unopposed)
            return _verified(qid)

        dispatch = DetailDispatch(main, investigate=seat)
        batch = [_question("source"), _question("child", "source"), _question("unrelated")]
        assert (await dispatch.run(batch))["ready"]
        clash = await dispatch.run([_question("opponent")])
        assert clash["ready"] is False
        assert clash["receipts"][0]["facts"] == [unopposed]
        assert clash["receipts"][0]["unknown"] == ["Conflicting evidence at src/shared.py:7."]
        rechecked = await dispatch.run(batch)
        assert rechecked["ready"] is False
        source, child, unrelated = rechecked["receipts"]
        assert source["status"] == child["status"] == "unknown"
        assert source["facts"] == [] and source["unknown"] == clash["receipts"][0]["unknown"]
        assert child["unknown"] == ["Dependency source is not verified."]
        assert unrelated == _verified("unrelated")

        dispatch.stop()
        next_turn = DetailDispatch(main, investigate=seat)
        assert await next_turn.run([_question("source", text="Check the new excerpt")]) == {
            "ready": True,
            "receipts": [_verified("source", contradictory)],
        }

    _run(scenario)


def test_failed_or_malformed_receipts_do_not_claim_verification():
    async def scenario():
        async def seat(_main, _level, question, _deps):
            qid = question["id"]
            if qid == "exception":
                raise TimeoutError("internal error detail")
            if qid == "wrong-id":
                return _verified("other")
            if qid == "invalid-citation":
                return _verified(qid, _fact("src/a.py", True))
            return {"question_id": qid, "status": "verified", "facts": [], "unknown": []}

        dispatch = DetailDispatch(object(), investigate=seat)
        reasons = {
            "exception": "Detail investigation failed (TimeoutError).",
            "wrong-id": "Detail seat did not return a receipt for this question.",
            "invalid-citation": "Detail seat returned an invalid fact citation.",
            "no-evidence": "No usable file and line evidence or complete negative coverage was returned.",
        }
        result = await dispatch.run([_question(qid) for qid in reasons])
        assert result["ready"] is False
        assert [receipt["question_id"] for receipt in result["receipts"]] == list(reasons)
        for receipt in result["receipts"]:
            assert receipt["status"] == "unknown" and receipt["facts"] == []
            assert reasons[receipt["question_id"]] in receipt["unknown"]
            assert "internal error detail" not in str(receipt)

    _run(scenario)
