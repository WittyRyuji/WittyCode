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
    assert findings == []


def test_private_instances_include_import_aliases_reflection_and_dynamic_receivers():
    texts = {
        "core/source/engine.py": "class Engine: pass\n",
        "core/source/local.py": "from .engine import Engine\nEngine()._local()\n",
        "desktop/page.py": """from core.source.engine import Engine as E
from core.source import engine
async def run(host: E, other):
    alias = host
    alias._read()
    client = E()
    client._write = 1
    getattr(engine.Engine(), '_inspect')()
    setattr(host, '_state', None)
    delattr(host, '_expired')
    hasattr(host, '__class__')
    return other.child._cache

def separate(host):
    return getattr(host, '_unknown', None)
""",
    }
    unresolved = []
    assert layers(texts, instances=unresolved) == {
        f"L6|desktop/page.py|core/source/engine.py:{name}"
        for name in ("_read", "_write", "_inspect", "_state", "_expired")
    }
    assert unresolved == [
        "desktop/page.py:12 other.child._cache",
        "desktop/page.py:15 host._unknown",
    ]


def test_instance_owners_follow_injected_fields_without_leaking_between_classes():
    texts = {
        "core/source/engine.py": "class Engine: pass\n",
        "desktop/page.py": """from core.source.engine import Engine
class Page:
    selected: Engine
    def __init__(self, engine: Engine):
        self.engine = engine
    def display(self):
        self.engine._open()
        self.selected._refresh()
class Other:
    def display(self):
        self.engine._private()
""",
    }
    unresolved = []
    assert layers(texts, instances=unresolved) == {
        "L6|desktop/page.py|core/source/engine.py:_open",
        "L6|desktop/page.py|core/source/engine.py:_refresh",
    }
    assert unresolved == ["desktop/page.py:11 self.engine._private"]


def test_package_cycles_include_type_only_imports_between_different_modules():
    texts = {
        "core/fusion/__init__.py": "",
        "core/fusion/host.py": "if TYPE_CHECKING:\n    from core.session.turn.record import Turn\n",
        "core/session/turn/record.py": "class Turn: pass\n",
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
