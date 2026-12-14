# --------------------------------------------------------------------------
# Info      :   Calculate plan complexity from files, import relations and acceptance conditions.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-09
# Guide     :   Use the owning subsystem to bind this module to a project or turn.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Calculate plan complexity without requiring evidence-seat source citations."""

import ast
import io
import math
import os
import re
import tokenize
from pathlib import Path, PurePosixPath

from core.fusion.task.job_store import DomainError
from core.tool.local_file import open_local

_CODE_SUFFIXES = (".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")
_TS_IMPORT = re.compile(
    r"""import\s+(?:type\s+)?(?:[\w$*{},\s]+\s+from\s+)?["']([^"']+)["']\s*;?"""
)
_HEADER_SPACE = re.compile(r"(?:\s|//[^\n]*|/\*[\s\S]*?\*/)*")


def _module(path):
    path = PurePosixPath(path)
    if path.suffix in _CODE_SUFFIXES:
        path = path.with_suffix("")
    if path.name == "__init__":
        path = path.parent
    return path.as_posix().replace("/", ".")


def _python_header(text):
    tokens = tokenize.generate_tokens(io.StringIO(text).readline)
    try:
        for token in tokens:
            if token.type in (tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.STRING):
                continue
            if token.type != tokenize.NAME or token.string not in ("from", "import"):
                break
            statement = [token]
            for following in tokens:
                statement.append(following)
                if following.type in (tokenize.NEWLINE, tokenize.ENDMARKER):
                    break
            yield from ast.parse(tokenize.untokenize(statement)).body
    except (SyntaxError, tokenize.TokenError):
        return


def _import_relations(project, files):
    if project is None:
        return set()
    root = Path(project).resolve()

    def resolve(parts):
        candidate = root.joinpath(*parts)
        candidates = [candidate]
        stem = candidate.with_suffix("") if candidate.suffix in _CODE_SUFFIXES else candidate
        candidates.extend(Path(str(stem) + suffix) for suffix in _CODE_SUFFIXES)
        candidates.append(candidate / "__init__.py")
        candidates.extend(candidate / ("index" + suffix) for suffix in _CODE_SUFFIXES[1:])
        for path in candidates:
            try:
                relative = path.resolve().relative_to(root).as_posix()
            except ValueError:
                continue
            if path.is_file():
                return _module(relative)
        return None

    relations = set()
    for file in files:
        path = PurePosixPath(file)
        if path.suffix not in _CODE_SUFFIXES:
            continue
        try:
            with os.fdopen(open_local(root, path.parts), "r", encoding="utf-8-sig") as stream:
                text = stream.read()
        except (OSError, UnicodeError):
            # New files have no import header; their relations come from Main's declaration.
            continue
        caller = _module(file)
        imported = []
        if path.suffix == ".py":
            for node in _python_header(text):
                if isinstance(node, ast.Import):
                    imported.extend(resolve(alias.name.split(".")) for alias in node.names)
                elif isinstance(node, ast.ImportFrom):
                    package = path.parent.parts
                    base = list(package[: len(package) - node.level + 1]) if node.level else []
                    base += node.module.split(".") if node.module else []
                    imported.extend(
                        resolve([*base, alias.name]) or resolve(base) for alias in node.names
                    )
        else:
            while True:
                text = text[_HEADER_SPACE.match(text).end() :]
                match = _TS_IMPORT.match(text)
                if match is None:
                    break
                name = match[1]
                parts = (
                    [*path.parent.parts, *name.split("/")]
                    if name.startswith(".")
                    else name.split("/")
                )
                imported.append(resolve(parts))
                text = text[match.end() :]
        relations.update((caller, callee) for callee in imported if callee and callee != caller)
    return relations


def calculate(detail, tasks, quality, project=None):
    def fail(message):
        raise DomainError("fusion.order.complexity", model_message=message)

    if not isinstance(detail, dict) or set(detail) != {"files", "relations", "acceptance"}:
        fail("complexity_detail requires files, relations and acceptance lists")
    if any(not isinstance(detail[k], list) for k in detail):
        fail("complexity_detail fields must be lists")

    def text(value):
        if not isinstance(value, str) or not value.strip():
            fail("Detail values must be nonempty text")
        return value.strip()

    def path(value):
        value = text(value)
        p = PurePosixPath(value)
        if (
            "\\" in value
            or p.is_absolute()
            or any(part in ("..", ".") for part in value.split("/"))
            or ":" in value
            or value.endswith("/")
        ):
            fail("File paths must be normalized project-relative files")
        return value

    files, relations, acceptance = set(), set(), set()
    for row in detail["files"]:
        if not isinstance(row, dict) or set(row) != {"path"}:
            fail("File detail requires path")
        files.add(path(row["path"]))
    for row in detail["relations"]:
        if not isinstance(row, dict) or set(row) != {"caller", "callee"}:
            fail("Relation detail requires caller and callee")
        pair = (_module(text(row["caller"])), _module(text(row["callee"])))
        if pair[0] == pair[1]:
            fail("Relations must cross modules")
        relations.add(pair)
    relations.update(_import_relations(project, files))
    for row in detail["acceptance"]:
        if not isinstance(row, dict) or set(row) != {"object", "condition"}:
            fail("Acceptance detail requires object and condition")
        acceptance.add((text(row["object"]), text(row["condition"])))
    if not acceptance:
        fail("Acceptance conditions are required")
    for task in tasks:
        for value in task["paths"]:
            if path(value) not in files:
                fail("Task paths must be exact files in complexity_detail")
    if type(quality) is not int or not 0 <= quality <= 100:
        fail("Invalid trusted quality preference")
    n, x, y = len(files), 1 + len(relations), len(acceptance)
    if not files:
        if not tasks or relations or any(t.get("outputs") or not t.get("inputs") for t in tasks):
            fail("A read-only plan requires existing inputs, no changes and no outputs")
        return {
            "N": 0,
            "x": x,
            "y": y,
            "Q": quality,
            "H": None,
            "T": None,
            "complex": False,
            "read_only": True,
            "files": [],
        }
    h = n ** math.log2(x) + y
    q = quality / 100
    threshold = 6 - 3 * q * q * (3 - 2 * q)
    return {
        "N": n,
        "x": x,
        "y": y,
        "Q": quality,
        "H": h,
        "T": threshold,
        "complex": h >= threshold,
        "files": sorted(files),
    }
