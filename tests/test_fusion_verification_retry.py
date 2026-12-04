# --------------------------------------------------------------------------
# Info      :   A failed check recovers inside its original tool call, never by asking the main…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-25
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""A failed check recovers inside its original tool call, never by asking the main model to replay the batch."""

from __future__ import annotations


import pytest

from tests.fake_responses import call
from tests.test_fusion_acceptance_runtime import GATES

pytestmark = pytest.mark.fusion_gates(*GATES)


def _evidence():
    return call(
        "submit_report",
        {
            "status": "done",
            "summary": "Inventory check complete.",
            "evidence": ["Listed the delivery directory: inventory.txt exists."],
        },
    )
