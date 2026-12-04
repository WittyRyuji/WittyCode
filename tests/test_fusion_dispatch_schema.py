# --------------------------------------------------------------------------
# Info      :   Exercise frozen dispatch at the Responses wire boundary.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   No provider, account or model is required for these regression cases.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Keep first dispatch sparse without weakening the local authorization boundary."""

from __future__ import annotations

import pytest

from desktop.core.provider.openai.responses import Shape, build_request
from desktop.core.fusion.tool_contract import (
    SINGLE_UNIT,
    UNIT_BATCH,
    UNIT_DELEGATE,
    valid_unit_action,
)


@pytest.mark.parametrize("flat", [True, False])
def test_frozen_actions_preserve_optional_fields_on_wire(flat: bool) -> None:
    """Both declaration shapes opt out of strict normalization only for frozen actions."""

    def declarations(*tools):
        body = build_request(
            model="demo",
            instructions="",
            items=[],
            tools=tools,
            reasoning=None,
            shape=Shape(flat_tools=flat),
        )
        return body["tools"] if flat else body["tools"][0]["tools"]

    single, batch = declarations(UNIT_DELEGATE, UNIT_BATCH)
    assert single["strict"] is False and batch["strict"] is False
    assert single["parameters"]["required"] == ["unit"]
    assert batch["parameters"]["properties"]["tasks"]["items"] == single["parameters"]
    assert "strict" not in declarations(SINGLE_UNIT)[0]


def test_first_dispatch_is_not_a_budget_decision() -> None:
    """Optional fields must be omitted, not converted to synthetic authorizations."""

    assert valid_unit_action({"unit": "s0"})
    assert not valid_unit_action(
        {
            "unit": "s0",
            "resume": False,
            "replan": False,
            "user_question": "",
            "budget_decision": {"review": "", "action": "continue", "steps": 1, "seconds": 1},
        }
    )
