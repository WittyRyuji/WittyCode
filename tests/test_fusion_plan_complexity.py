# --------------------------------------------------------------------------
# Info      :   Test fusion plan complexity.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-09
# Guide     :   Run with the managed test runner.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import pytest

from core.fusion.job_store import DomainError
from core.fusion.plan_complexity import calculate


SOURCE = {"path": "src/a.py", "line": 1}
VERIFIED = {("src/a.py", 1)}


def detail(n=2, relations=1, conditions=2):
    return {
        "files": [{"path": f"src/{i}.py", "source": SOURCE} for i in range(n)],
        "relations": [
            {"caller": "a", "callee": str(i), "source": SOURCE} for i in range(relations)
        ],
        "acceptance": [
            {"object": "a", "condition": str(i), "source": SOURCE} for i in range(conditions)
        ],
    }


def test_threshold_and_deduplication():
    value = detail()
    value["files"].append(value["files"][0])
    value["relations"].append(value["relations"][0])
    value["acceptance"].append(value["acceptance"][0])
    low = calculate(value, [{"paths": ["src/0.py"]}], VERIFIED, 61)
    high = calculate(value, [], VERIFIED, 62)
    assert (low["N"], low["x"], low["y"], low["H"]) == (2, 2, 2, 4)
    assert not low["complex"] and high["complex"]
    assert calculate(detail(4, 2, 2), [], VERIFIED, 50)["H"] == pytest.approx(11)


def test_file_and_relation_curves_and_the_full_quality_range():
    assert [calculate(detail(4, r), [], VERIFIED, 50)["H"] for r in range(4)] == pytest.approx(
        [3, 6, 11, 18]
    )
    for n in range(1, 9):
        assert calculate(detail(n, 0), [], VERIFIED, 50)["H"] == 3
        assert calculate(detail(n, 1), [], VERIFIED, 50)["H"] == n + 2
    points = [calculate(detail(1, 0), [], VERIFIED, q) for q in range(101)]
    assert [points[q]["T"] for q in (0, 50, 100)] == [6, 4.5, 3]
    assert all(a["T"] > b["T"] for a, b in zip(points, points[1:]))
    assert not points[99]["complex"] and points[100]["complex"]
    assert calculate(detail(4, 1), [], VERIFIED, 0)["complex"]
    assert all(not calculate(detail(1, 0, 1), [], VERIFIED, q)["complex"] for q in range(101))


def test_read_only_scope_is_not_scored_and_does_not_hide_writes():
    scope = detail(0, 0, 1)
    task = {
        "paths": [],
        "inputs": [{"artifact": "src/a.py", "contract": "reference", "source": SOURCE}],
        "outputs": [],
    }
    result = calculate(scope, [task], VERIFIED, 100)
    assert result["read_only"] and result["H"] is None and result["files"] == []
    for change in ({"paths": ["new.py"]}, {"outputs": [{"artifact": "new.py"}]}, {"inputs": []}):
        with pytest.raises(DomainError):
            calculate(scope, [{**task, **change}], VERIFIED, 100)


def test_rejects_unverified_and_out_of_scope():
    with pytest.raises(DomainError):
        calculate(detail(), [], set(), 50)
    with pytest.raises(DomainError):
        calculate(detail(), [{"paths": ["src/other.py"]}], VERIFIED, 50)
    with pytest.raises(DomainError):
        calculate({**detail(), "score": 1}, [], VERIFIED, 50)
