# --------------------------------------------------------------------------
# Info      :   Check the agreed code conventions: file headers, file length and import direction.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Reads tracked sources only; runs with the rest of the suite in CI and pre-push.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""File headers (G2), at most 1000 lines per implementation file (G3) and the import direction."""

from __future__ import annotations

import ast
import re
import subprocess
from importlib.util import resolve_name
from pathlib import Path, PurePosixPath

import pytest

ROOT = Path(__file__).resolve().parents[1]
SKIP = ("sandbox/", "outputs/", "spikes/", "fixtures/", "evals/tasks/")
FIELDS = ("Info", "Author", "Date", "Guide", "Version", "Changelog")
LIMIT = 1000

CORE_FORBIDDEN = re.compile(
    r"(desktop\.(ui|setting|localization|assembly|sandbox)|PySide6|pytest|tests)(\.|$)"
)
NEW_CORE_FORBIDDEN = re.compile(r"(desktop|PySide[26]|PyQt[56]|qasync|pytest|tests)(\.|$)")
MODEL_PROTOCOL_FORBIDDEN = re.compile(r"core\.(harness|fusion|tool)(\.|$)")
HARNESS_FORBIDDEN = re.compile(
    r"(?:desktop\.)?core\.(provider\.(chatgpt|api|acp|factory|grok)|llm|devin|factory|chatgpt)(\.|$)"
)


def _sources(root=ROOT) -> list[str]:
    def paths(*args):
        data = subprocess.check_output(["git", "ls-files", "-z", *args], cwd=root)
        return {p.decode("utf-8") for p in data.split(b"\0") if p}

    listed = paths("--cached", "--", "*.py")
    listed.update(
        paths(
            "--others",
            "--exclude-standard",
            "--",
            *(
                f":(glob){base}/**/*.py"
                for base in ("core", "desktop", "workspace", "tests", "scripts")
            ),
        )
    )
    return sorted(path for path in listed if not path.startswith(SKIP) and (root / path).is_file())


def test_conventions_also_cover_unstaged_new_product_sources(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    source = tmp_path / "core" / "new module.py"
    source.parent.mkdir()
    source.write_text("from desktop import ui", encoding="utf-8")
    assert _sources(tmp_path) == ["core/new module.py"]


def _imports(path: str, source: str | None = None) -> list[tuple[int, str]]:
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8") if source is None else source)
    package = ".".join(PurePosixPath(path).parent.parts)
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found += [(node.lineno, alias.name) for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            module = resolve_name("." * node.level + (node.module or ""), package)
            found += [(node.lineno, f"{module}.{alias.name}") for alias in node.names]
    return found


@pytest.mark.parametrize(
    ("path", "source", "rule"),
    [
        ("core/prompt/input.py", "from desktop import ui as host", NEW_CORE_FORBIDDEN),
        ("core/harness/runtime.py", "from ..provider import acp", HARNESS_FORBIDDEN),
        (
            "core/harness/runtime.py",
            "from core.provider.grok.account import GrokAccount",
            HARNESS_FORBIDDEN,
        ),
        ("desktop/core/harness/builtin_tools.py", "from .. import factory", HARNESS_FORBIDDEN),
        (
            "core/tool/registry.py",
            "from desktop.core.harness import builtin_tools",
            NEW_CORE_FORBIDDEN,
        ),
    ],
)
def test_import_rules_also_cover_package_members_and_relative_names(path, source, rule):
    assert any(rule.match(name) for _, name in _imports(path, source))


def test_every_python_file_starts_with_the_agreed_header():
    missing = []
    for path in _sources():
        lines = (ROOT / path).read_text(encoding="utf-8").splitlines()
        if not any(line.strip() for line in lines):
            continue  # an empty __init__.py needs none
        while lines and (lines[0].startswith("#!") or re.match(r"#.*coding[:=]", lines[0])):
            lines.pop(0)
        if not lines or not re.fullmatch(r"# -{74}", lines[0]):
            missing.append(path)
            continue
        closing = next(
            (n for n, line in enumerate(lines[1:30], 1) if re.fullmatch(r"# -{74}", line)), None
        )
        block = lines[1:closing] if closing else []
        names = [m[1] for line in block if (m := re.match(r"# (\w+)\s+:   \S", line))]
        continued = all(
            re.match(r"# (\w+)\s+:   \S", line) or re.match(r"# {15}\S", line) for line in block
        )
        if names != list(FIELDS) or not continued:
            missing.append(path)
    assert not missing, f"{len(missing)} files lack the header, e.g. {missing[:5]}"


def test_implementation_files_stay_within_the_line_limit():
    over = []
    for path in _sources():
        if path.startswith("tests/"):
            continue
        count = len((ROOT / path).read_text(encoding="utf-8").splitlines())
        if count > LIMIT:
            over.append(f"{path} ({count})")
    assert not over, f"over {LIMIT} lines: {over}"


def test_the_core_imports_no_desktop_host_window_or_test_code():
    wrong = [
        f"{path}:{line} {name}"
        for path in _sources()
        if path.startswith(("core/", "desktop/core/"))
        for line, name in _imports(path)
        if (NEW_CORE_FORBIDDEN if path.startswith("core/") else CORE_FORBIDDEN).match(name)
    ]
    assert not wrong, wrong


def test_model_wire_protocols_cannot_start_a_loop_dispatch_work_or_execute_a_tool():
    wrong = [
        f"{path}:{line} {name}"
        for path in _sources()
        if path.startswith(
            ("core/provider/chatgpt/", "core/provider/common/", "core/provider/api/")
        )
        for line, name in _imports(path)
        if MODEL_PROTOCOL_FORBIDDEN.match(name) and name != "core.harness.errors.WittyHarnessError"
    ]
    assert not wrong, wrong


def test_the_host_copy_contains_every_imported_desktop_ui_module():
    from scripts.build_release import HOST_PACKAGES

    required = {
        name.split(".")[2]
        for path in _sources()
        if path.startswith("desktop/")
        for _, name in _imports(path)
        if name.startswith("desktop.ui.")
    }
    assert not required - HOST_PACKAGES, sorted(required - HOST_PACKAGES)


def test_the_harness_imports_no_provider_adapter():
    wrong = [
        f"{path}:{line} {name}"
        for path in _sources()
        if path.startswith(("core/harness/", "desktop/core/harness/"))
        for line, name in _imports(path)
        if HARNESS_FORBIDDEN.match(name)
    ]
    assert not wrong, wrong
