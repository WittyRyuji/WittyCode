# --------------------------------------------------------------------------
# Info      :   Exercise shared planning and the advisory rating contract.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Assert public formats without model traffic.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Plan validation and evidence-qualified ratings do not grant execution approval."""

from __future__ import annotations

import asyncio
import json

import pytest

from core.fusion.task.work_policy import PLAN_FORMAT
from core.harness import planning
from core.harness import plan_approval
from core.harness import rating


def unit_facts(raw):
    """A caller's own validator: the shared parser leaves the plan's format to it."""
    if not isinstance(raw, dict) or set(raw) != {"units"}:
        raise ValueError("A plan holds only units")
    return raw["units"], None


def test_shared_plan_validation_preserves_the_callers_format_and_authority() -> None:
    """Normalize input without accepting a model's attempted authority fields."""

    assert "does not authorize execution" in plan_approval.DECLARATION["description"]
    assert "does not authorize execution" in PLAN_FORMAT
    # The paths are the write scope that work orders lease; listing a shared input serializes them.
    assert "leave out what a task only reads" in PLAN_FORMAT
    assert plan_approval.parse({"plan": "  ## Verify the design  "}) == ("## Verify the design", "")
    assert plan_approval.parse({"plan": "z" * 100_001})[1]
    assert planning.parse_plan('{"units":[]}', validate=unit_facts, structured=True)[0] == []
    with pytest.raises(ValueError, match="only units"):
        planning.parse_plan('{"units": [], "approved": true}', validate=unit_facts, structured=True)


def test_a_structured_plan_inside_one_code_fence_is_read_and_other_text_is_still_refused():
    fenced = '```json\n{"units":[]}\n```'
    assert planning.parse_plan(fenced, validate=unit_facts, structured=True)[0] == []
    assert (
        planning.parse_plan('```\n{"units":[]}\n```', validate=unit_facts, structured=True)[0] == []
    )
    with pytest.raises(ValueError):
        planning.parse_plan('Here it is: {"units":[]}', validate=unit_facts, structured=True)
    with pytest.raises(ValueError):
        planning.parse_plan(
            '```json\n{"units":[]}\n```\nand more', validate=unit_facts, structured=True
        )


def test_rating_cites_only_observed_evidence_and_never_accepts_a_result() -> None:
    """Check score ranges, evidence index bounds, and the verdict-free payload."""

    async def infer(instructions: str, payload: str) -> str:
        """Return one advisory with its evidence in scope."""

        assert "not a verdict" in instructions
        assert json.loads(payload) == {
            "goal": "verify one constraint",
            "deliverable": "report",
            "evidence": ["one independent check succeeded"],
        }
        return '{"goal":8,"evidence":9,"citations":[1],"reason":"One constraint was checked."}'

    actual = asyncio.run(
        rating.evaluate(
            infer,
            goal="verify one constraint",
            deliverable="report",
            evidence=("one independent check succeeded",),
        )
    )
    assert actual == rating.Rating(8, 9, (1,), "One constraint was checked.")
    with pytest.raises(ValueError, match="not provided"):
        rating.parse(
            '{"goal":8,"evidence":9,"citations":[2],"reason":"unsupported"}', evidence_count=1
        )
    with pytest.raises(ValueError, match="needs citations"):
        rating.parse(
            '{"goal":8,"evidence":9,"citations":[],"reason":"unsupported"}', evidence_count=0
        )
    assert not rating.requested("What is a rating?")
    assert rating.requested("Rate this result.")
    assert rating.requested("请给这份报告打分。")
    assert rating.requested("Deliver the design.", approved_design=True)
