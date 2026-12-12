# --------------------------------------------------------------------------
# Info      :   Enforce the live import-layer migration ratchet.
# Author    :   WittyCode contributors
# Date      :   2026-12-10
# Guide     :   Existing violations are inventoried; new ones must not enter the tree.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Behavioral checks for architecture rules and the source-tree baseline."""

from __future__ import annotations

import json

from architecture.checks import HERE, ROOT, compare, components, layers, snapshot


def test_layer_debt_does_not_grow():
    """Compare exact violation identities, not only their count."""

    baseline = json.loads((HERE / "baseline.json").read_text(encoding="utf-8"))
    findings = snapshot(ROOT)["layers"]
    assert compare({"layers": findings}, baseline) == []
    assert not [
        row
        for row in findings
        if row.startswith(("L1|", "L2|", "L3|", "L4|", "L5|", "L5.package|", "L7|"))
    ]


def test_package_cycles_include_type_only_imports_between_different_modules():
    texts = {
        "core/fusion/__init__.py": "",
        "core/fusion/host.py": "if TYPE_CHECKING:\n    from core.session.record import Turn\n",
        "core/session/record.py": "class Turn: pass\n",
        "core/session/engine.py": "from core.fusion import FusionTeam\n",
    }
    assert layers(texts) == {"L5.package|core/fusion/|core/session/"}
    texts["core/fusion/host.py"] = "from typing import Protocol\nclass Turn(Protocol): pass\n"
    assert layers(texts) == set()


def test_breaking_a_large_cycle_can_leave_a_smaller_existing_component():
    """A migration may reduce an SCC without being mistaken for new architecture debt."""

    assert compare({"layers": ["L5|a|b"]}, {"layers": ["L5|a|b|c"]}) == []
    assert compare({"layers": ["L5|a|d"]}, {"layers": ["L5|a|b|c"]}) == ["layers: L5|a|d"]


def test_layer_scanner_resolves_relative_imports_and_three_file_cycles():
    """Exercise the scanner independently of the repository's existing violations."""

    texts = {
        "core/fusion/demo.py": "from core.provider.chatgpt import transport\n",
        "core/provider/chatgpt/__init__.py": "",
        "core/provider/chatgpt/transport.py": "from ..api import transport\n",
        "core/provider/api/__init__.py": "",
        "core/provider/api/transport.py": "",
        "core/provider/acp/probe.py": "from ..chatgpt import transport\n",
        "core/session/probe.py": "from core.fusion import demo\n",
        "core/probe.py": "from desktop import probe\n",
        "desktop/probe.py": "",
        "core/a.py": "from . import b\n",
        "core/b.py": "from . import c\n",
        "core/c.py": "from . import a\n",
    }
    findings = layers(texts)
    assert "L1|core/fusion/demo.py|core/provider/chatgpt/transport.py" in findings
    assert "L2|core/session/probe.py|core/fusion/demo.py" in findings
    assert "L3|core/provider/chatgpt/transport.py|core/provider/api/transport.py" in findings
    assert "L4|core/provider/acp/probe.py|core/provider/chatgpt/transport.py" in findings
    assert "L7|core/probe.py|desktop/probe.py" in findings
    assert "L5|core/a.py|core/b.py|core/c.py" in findings
    assert components({"a": {"b"}, "b": {"c"}, "c": {"a"}, "d": set()}) == [("a", "b", "c")]
