# --------------------------------------------------------------------------
# Info      :   The fixed gates reject malformed model calls before runtime work begins.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-19
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The fixed gates reject malformed model calls before runtime work begins."""

import pytest

from core.fusion.tool.contract import (
    RATE_DECLARATION,
    REPORT_DECLARATION,
    REPORT_PARAMETERS,
    REPORT_TOKENS,
    ROUTE_DECLARATION,
    ROUTE_PARAMETERS,
    Route,
    parse_ratings,
)
from core.prompt.estimate import estimate_text
from core.tool.registry import ToolError, validate_arguments


BRIEF = {
    "workstream": "Login flow",
    "identity": "Coder",
    "goal": "Handle expired sessions.",
    "constraints": "Keep the existing interface.",
    "acceptance": "Run the session tests.",
    "paths": ["core/session/conversation.py"],
    "budget": {"steps": 12, "seconds": 90},
}
REPORT = {
    "status": "done",
    "summary": "Expired sessions are handled.",
    "evidence": ["session tests: passed"],
    "notes": ["Use the test clock."],
    "ratings": [{"record": "clock", "score": 1, "reason": "Avoided wall time."}],
}
ROUTE = {"destination": "coder", "reason": "One coherent change.", "verification": "runner"}


def test_rate_records_schema_and_parser_stay_strict():
    items = RATE_DECLARATION["parameters"]["properties"]["ratings"]["items"]
    assert items["required"] == ["record", "score", "reason"]
    assert REPORT_PARAMETERS["properties"]["ratings"]["items"]["required"] == ["record"]
    valid, problems = parse_ratings({"ratings": [{"record": "clock", "score": 0}]}, ("clock",))
    assert valid == {} and "reason" in problems[0]
    valid, problems = parse_ratings(
        {"ratings": [{"record": "not-read", "score": 1, "reason": "Wrong."}]}, ("clock",)
    )
    assert valid == {} and problems == ("Only records read in this turn can be rated.",)
    assert "not-read" not in problems[0]


@pytest.mark.parametrize(
    "declaration, name, parameters, args",
    [
        (
            REPORT_DECLARATION,
            "submit_report",
            REPORT_DECLARATION["parameters"],
            {key: value for key, value in REPORT.items() if key != "ratings"},
        ),
        (ROUTE_DECLARATION, "submit_route", ROUTE_PARAMETERS, ROUTE),
    ],
)
def test_declarations_validate_with_harness(declaration, name, parameters, args):
    assert declaration["name"] == name and declaration["description"]
    assert declaration["parameters"] is parameters
    assert validate_arguments(parameters, args) == args
