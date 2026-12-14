# --------------------------------------------------------------------------
# Info      :   Keep the test inventory and plan-to-test selectors executable.
# Author    :   WittyCode contributors
# Date      :   2026-12-10
# Guide     :   Pending requirements remain visible until their real acceptance runs pass.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Catalog consistency and final-acceptance accounting."""

from __future__ import annotations

import json

from architecture.catalog import CATALOG, REQUIREMENTS, ROOT, inventory, validate
from scripts.check_module_contracts import CASES


def test_catalog_inventory_and_selectors_exist():
    """Inventory all current test modules and frontend checks, not a historical file count."""

    data = json.loads(CATALOG.read_text(encoding="utf-8"))
    actual = inventory(ROOT)
    assert validate(data, actual) == []
    for case in CASES:
        module, test = case.split("::")
        assert test in actual[f"tests/test_{module}.py"]


def test_catalog_distinguishes_inventory_from_complete_acceptance():
    """An existing test file does not falsely verify an unimplemented requirement."""

    actual = {"tests/test_demo.py": ["test_runs"]}
    data = {
        "inventory": actual,
        "requirements": {
            key: {"state": "pending", "cases": ["tests/test_demo.py::test_runs"]}
            for key in REQUIREMENTS
        },
    }
    assert validate(data, actual) == []
    assert len(validate(data, actual, complete=True)) == len(REQUIREMENTS)
