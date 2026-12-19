# --------------------------------------------------------------------------
# Info      :   Ratchet backend naming toward the common provider contract.
# Author    :   WittyCode contributors
# Date      :   2026-12-10
# Guide     :   Signature and runtime behavior belong to the later provider contract suite.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Backend file and public class naming inventory."""

from __future__ import annotations

import json

from architecture.checks import HERE, ROOT, naming, snapshot


def test_naming_debt_does_not_grow():
    """The initial baseline records missing target interfaces explicitly."""

    baseline = json.loads((HERE / "baseline.json").read_text(encoding="utf-8"))
    assert not set(snapshot(ROOT)["naming"]) - set(baseline["naming"])


def test_naming_recognizes_a_completed_target_class():
    """Recognize a real target definition rather than a matching comment or alias."""

    path = "core/provider/chatgpt/account.py"
    before = naming({})
    after = naming({path: "class ChatGPTAccount:\n    pass\n"})
    assert f"file|{path}" in before and f"file|{path}" not in after
    assert f"class|{path}|ChatGPTAccount" not in after
