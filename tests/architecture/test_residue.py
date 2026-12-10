# --------------------------------------------------------------------------
# Info      :   Track old architecture paths in every versioned source consumer.
# Author    :   WittyCode contributors
# Date      :   2026-12-10
# Guide     :   The same scanner runs on packaged source during release preflight.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Migration residue checks consume target.py, not a second path list."""

from __future__ import annotations

import json

from architecture.checks import HERE, ROOT, residue, snapshot


def test_residue_does_not_grow():
    """Do not reintroduce an old reference after moving a caller."""

    baseline = json.loads((HERE / "baseline.json").read_text(encoding="utf-8"))
    assert not set(snapshot(ROOT)["residue"]) - set(baseline["residue"])


def test_residue_includes_engineering_consumers():
    """Cover the test, eval, versioned sandbox and script consumers named in the plan."""

    paths = [
        f"{folder}/probe.py" for folder in ("tests", "evals", "sandbox", "scripts", "dev-tool")
    ]
    old = ".".join(("core", "provider", "factory_session"))
    findings = residue(dict.fromkeys(paths, f"import {old}\n"), paths)
    assert findings == {f"reference|{path}|{old}" for path in paths}
