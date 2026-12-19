# --------------------------------------------------------------------------
# Info      :   Check desktop catalogs and Python display strings without starting the app.
# Author    :   WittyCode contributors
# Date      :   2026-12-13
# Guide     :   scripts/check_ci.py --part frontend also runs the page and host checks.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Check shipped Python sources, not examples, tests, generated pages or dependencies."""

from __future__ import annotations

import ast
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from desktop.localization.messages import BASE, arguments, catalogs  # noqa: E402

# The named definitions parse user input, preserve wire/file formats, or supply model instructions.
# These are not exceptions for UI calls in the same module.
RETAINED = {
    "core/fusion/context/map.py": {"_TRAITS", "_FIELDS", "_FIELD", "sections", "parse"},
    "core/fusion/drive/filter.py": {"_OVERRIDE"},
    "core/fusion/native/guard.py": {"safe_errors"},
    "core/fusion/recovery/manual.py": {"resume_notice"},
    "core/fusion/recovery/restore.py": {"_RESUME_TEXTS"},
    "core/harness/rating.py": {"_REQUEST", "_APPROVAL"},
    "core/importer/base.py": {"TOOL_PREFIX"},
    "core/importer/convert.py": {"_STOP_WORDS", "_KIND_HEADING", "_KIND_TEXT"},
    "core/memory/capture.py": {
        "_ASKED",
        "_STANDING_ZH",
        "_HEDGE",
        "_QUESTION",
        "_LEAD",
        "_TAIL",
        "_GLOBAL",
        "_PREFERENCE",
        "_RULE",
        "tags",
    },
    "core/memory/learn.py": {"_BREAK", "STOP_PAIRS"},
    "core/memory/recall.py": {"_STOP_PAIRS"},
    "core/memory/server.py": {"INSTRUCTIONS", "TOOLS"},
    "core/prompt/archive_attachments.py": {"text", "section", "content"},
    "core/prompt/attachment.py": {"DEFAULT_PROMPT", "TRUNCATED"},
    "core/prompt/instructions.py": {"_PRIORITY"},
    "core/session/goal/goal.py": {"_HOW_TO_END", "STOP_WORDS", "opening", "next_message"},
    "core/session/plan_mode.py": {"approve"},
    "core/session/recall/recall.py": {
        "_TRIGGERS",
        "_NEGATION",
        "_FILLER",
        "_GENERIC",
        "_STOPCHARS",
    },
    "core/session/title.py": {"is_default", "answer"},
}
# Wire metadata, tool results for the model, compaction markers and legacy sound filenames.
LITERALS = {
    "core/provider/acp/connection.py": {"WittyCode"},
    "core/harness/compact.py": {"USER (one message", "CONTEXT (one item"},
    "core/tool/file_access.py": {"Did you mean:"},
    "desktop/ui/media/sounds.py": {"top1.wav"},
    "core/memory/server.py": {
        "Search the shared memory",
        "Read a memory",
        "Remember something",
        "Correct a memory",
        "Forget a memory",
        "WittyCode shared memory",
    },
    "core/extension/plugin_server.py": {
        "连接器调用失败，请检查账号授权、服务权限和工具参数；可在设置 → 插件重新连接。",
        "Connector unavailable; check configuration and authorization in WittyCode settings",
        "Method not supported",
    },
}
TRANSLATORS = {
    "ui_text",
    "caption",
    "message",
    "present",
    "_present",
    "session_message",
    "ChoiceKey",
}
NOTICES = {
    "say",
    "notice",
    "_notice",
    "add_notice",
    "abort_turn",
    "give_up",
    "add_turn_notice",
    "append_error",
}
FIELDS = {
    "title",
    "label",
    "placeholder",
    "hint",
    "tooltip",
    "notice",
    "warning",
    "question",
    "ErrorMsg",
}


def _name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    return node.attr if isinstance(node, ast.Attribute) else ""


def _definition(node, parents):
    while node in parents:
        node = parents[node]
        if isinstance(node, ast.Assign):
            return _name(node.targets[0])
        if isinstance(node, ast.AnnAssign):
            return _name(node.target)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return node.name
    return ""


def _visible(node, parents, desktop):
    while node in parents:
        parent = parents[node]
        if isinstance(parent, ast.Call):
            return _name(parent.func) in NOTICES
        if isinstance(parent, ast.keyword):
            return parent.arg in FIELDS
        if isinstance(parent, ast.Dict) and node in parent.values:
            key = parent.keys[parent.values.index(node)]
            return isinstance(key, ast.Constant) and (
                key.value in FIELDS or desktop and key.value in {"message", "text", "description"}
            )
        if isinstance(parent, ast.Assign):
            return _name(parent.targets[0]) in FIELDS
        if isinstance(parent, ast.IfExp) and node is parent.test:
            return False
        if not isinstance(parent, (ast.IfExp, ast.JoinedStr, ast.BinOp, ast.BoolOp)):
            break
        node = parent
    return False


def problems(path: str, source: str, base: dict[str, str]) -> list[str]:
    tree = ast.parse(source, filename=path)
    parents = {child: n for n in ast.walk(tree) for child in ast.iter_child_nodes(n)}
    issues = []
    desktop = path.startswith("desktop/")
    for node, parent in parents.items():
        if isinstance(node, ast.Call) and node.args and _name(node.func) in TRANSLATORS:
            first = node.args[0]
            keys = (first.body, first.orelse) if isinstance(first, ast.IfExp) else (first,)
            supplied = {kw.arg for kw in node.keywords}
            for key in keys:
                if not isinstance(key, ast.Constant) or not isinstance(key.value, str):
                    continue
                if key.value not in base:
                    issues.append(f"{path}:{key.lineno}: missing key {key.value}")
                elif None not in supplied:
                    for name in sorted(arguments(base[key.value]) - supplied):
                        issues.append(f"{path}:{key.lineno}: {key.value} needs {name}")
        if (
            not isinstance(node, ast.Constant)
            or not isinstance(node.value, str)
            or isinstance(parent, ast.Expr)
        ):
            continue
        text = node.value.strip()
        if not text or text in LITERALS.get(path, ()) or text in base:
            continue
        if (
            re.search(r"[\u3400-\u9fff]", text)
            and _definition(node, parents) not in RETAINED.get(path, ())
            or (_visible(node, parents, desktop) and re.search(r"[A-Za-z\u3400-\u9fff]", text))
        ):
            issues.append(f"{path}:{node.lineno}: hardcoded display text {text!r}")
    return issues


def main() -> int:
    tables = catalogs()
    base = tables[BASE]
    issues = [] if "zh-CN" in tables else ["Missing zh-CN catalog"]
    count = 0
    for folder in ("core", "desktop", "workspace"):
        for directory, dirs, names in os.walk(ROOT / folder):
            dirs[:] = sorted(set(dirs) - {"node_modules", "__pycache__", "build", "dist"})
            for name in sorted(names):
                if name.endswith(".py"):
                    path = Path(directory) / name
                    issues.extend(
                        problems(
                            path.relative_to(ROOT).as_posix(),
                            path.read_text(encoding="utf-8-sig"),
                            base,
                        )
                    )
                    count += 1
    for issue in issues:
        print(issue)
    print(
        f"{len(tables)} catalogs, {len(base)} keys, {count} Python files, {len(issues)} localization issues"
    )
    return int(bool(issues))


if __name__ == "__main__":
    raise SystemExit(main())
