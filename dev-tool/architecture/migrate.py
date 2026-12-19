# --------------------------------------------------------------------------
# Info      :   Apply the pure file moves of target.py and rewrite every reference in one pass.
# Author    :   WittyCode contributors
# Date      :   2026-12-10
# Guide     :   Dry run by default; --apply moves the files with git and rewrites the references.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Mechanical part of the directory migration: ``git mv`` plus module-path and import rewriting.

Only manifest entries marked as a move are applied. Merges, splits and rewrites change file contents
and stay manual; once a merge is done by hand, ``--alias`` maps the old module to the new one.
Documentation (``*.md``), the manifest itself, the catalog and the baseline are never rewritten here.
"""

from __future__ import annotations

import argparse
import ast
import importlib.util
import json
import re
import runpy
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TEXT_SUFFIXES = {
    ".py",
    ".ts",
    ".tsx",
    ".mjs",
    ".js",
    ".json",
    ".ps1",
    ".yml",
    ".yaml",
    ".toml",
    ".txt",
}
SKIPPED = {
    "tests/catalog.json",
    "dev-tool/architecture/baseline.json",
    "dev-tool/architecture/target.py",
    "package-lock.json",
}
SKIPPED_PARTS = {"node_modules", "outputs", "__pycache__", ".git"}
PROTECTED_DOT = "\x01"


def module_of(path: str) -> str:
    """Dotted module name of a repository-relative Python path."""

    parts = path[:-3].split("/")
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def tracked_files(root: Path) -> list[str]:
    listed = subprocess.check_output(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=root
    )
    names = [n for n in listed.decode("utf-8").split("\0") if n]
    return [
        n
        for n in names
        if Path(n).suffix in TEXT_SUFFIXES
        and n not in SKIPPED
        and not SKIPPED_PARTS.intersection(Path(n).parts)
        and (root / n).is_file()
    ]


def destination(change: dict, taken: set[str]) -> str | None:
    """Where the file goes in the mechanical stage; merge sources are parked next to their target."""

    src, dst = change["src"], change["dst"]
    if change["action"] in ("移动", "拆分", "重写"):
        return None if src == dst else dst
    if change["action"] == "合并":
        parked = f"{dst.rpartition('/')[0]}/{src.rpartition('/')[2]}"
        return None if parked == src else parked
    return None


def select_moves(prefixes: list[str], manifest: list[dict], root: Path) -> list[tuple[str, str]]:
    moves, taken = [], set()
    for change in sorted(manifest, key=lambda c: c["action"] == "合并"):
        src = change["src"]
        dst = destination(change, taken)
        if dst is None or src is None:
            continue
        if prefixes and not any(src.startswith(p) for p in prefixes):
            continue
        if dst in taken:
            raise SystemExit(f"two sources want the same destination: {dst}")
        if not (root / src).exists():
            if (root / dst).exists():
                continue
            print(f"missing source and destination: {src}")
            continue
        if (root / dst).exists():
            raise SystemExit(f"destination already exists: {dst}")
        taken.add(dst)
        moves.append((src, dst))
    return moves


def split_import(node: ast.ImportFrom, names: dict[str, str], lines: list[str]) -> list[str] | None:
    """Rewrite ``from package import submodule`` when the submodule moved to another package."""

    moved = {}
    for alias in node.names:
        target = names.get(f"{node.module}.{alias.name}")
        if target:
            moved[alias.name] = target
    if not moved:
        return None
    indent = " " * node.col_offset
    out = []
    keep = [a for a in node.names if a.name not in moved]
    if keep:
        rendered = ", ".join(a.name + (f" as {a.asname}" if a.asname else "") for a in keep)
        out.append(f"{indent}from {node.module} import {rendered}")
    for alias in node.names:
        if alias.name not in moved:
            continue
        parent, _, base = moved[alias.name].rpartition(".")
        bound = alias.asname or (alias.name if alias.name != base else None)
        line = f"{indent}from {parent} import {base}" + (f" as {bound}" if bound else "")
        out.append(line.replace(".", PROTECTED_DOT))
    return out


def rewrite_text(text: str, pattern: re.Pattern | None, names: dict[str, str], is_python: bool):
    notes = []
    if is_python and names:
        try:
            tree = ast.parse(text)
        except SyntaxError:
            tree = None
        if tree:
            lines = text.split("\n")
            edits = []
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    new = split_import(node, names, lines)
                    if new is not None:
                        edits.append((node.lineno, node.end_lineno, new))
            for start, end, new in sorted(edits, reverse=True):
                lines[start - 1 : end] = new
            if edits:
                text = "\n".join(lines)
                notes.append(f"{len(edits)} submodule import(s)")
    if pattern is not None:
        text, count = pattern.subn(lambda m: names[m.group(0)], text)
        if count:
            notes.append(f"{count} module path(s)")
    return text.replace(PROTECTED_DOT, "."), notes


def build_patterns(names: dict[str, str], slash: dict[str, str]):
    def compile_keys(keys, boundary_before, boundary_after):
        if not keys:
            return None
        alternatives = "|".join(re.escape(k) for k in sorted(keys, key=len, reverse=True))
        return re.compile(f"{boundary_before}(?:{alternatives}){boundary_after}")

    dotted = compile_keys(names, r"(?<![\w.])", r"(?!\w)")
    slashed = compile_keys(slash, r"(?<![\w/.-])", r"(?![\w])")
    return dotted, slashed


def update_baseline(root: Path, names, slash, dotted, slashed) -> None:
    """Register the debt of the new layout, listing what only exists because files moved.

    A moved file is judged by the layer rules at its new place, so imports that were fine inside
    one package can become cross-package debt until the later steps rewire them. The final strict
    run (no baseline) is the gate that all of it is repaired.
    """

    spec = importlib.util.spec_from_file_location("arch_checks", HERE / "checks.py")
    checks = importlib.util.module_from_spec(spec)
    sys.modules["arch_checks"] = checks
    spec.loader.exec_module(checks)
    path = HERE / "baseline.json"
    old = json.loads(path.read_text(encoding="utf-8"))

    def carry(item: str) -> str:
        if dotted is not None:
            item = dotted.sub(lambda m: names[m.group(0)], item)
        if slashed is not None:
            item = slashed.sub(lambda m: slash[m.group(0)], item)
        return item

    current = checks.snapshot(root, None)
    carried = {kind: {carry(item) for item in old.get(kind, ())} for kind in current}
    path.write_text(
        json.dumps({kind: sorted(items) for kind, items in current.items()}, indent=2) + "\n",
        encoding="utf-8",
    )
    for kind, items in current.items():
        for item in sorted(set(items) - carried[kind]):
            print(f"debt that appears at the new place ({kind}): {item}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--src-prefix", action="append", default=[], help="select moves by source")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument(
        "--alias",
        action="append",
        default=[],
        metavar="OLD=NEW",
        help="rewrite a dotted module that was merged by hand, without moving any file",
    )
    args = parser.parse_args()
    root = args.root.resolve()
    manifest = runpy.run_path(str(HERE / "target.py"))["CHANGES"]
    moves = select_moves(args.src_prefix, manifest, root)
    names: dict[str, str] = {}
    slash: dict[str, str] = {}
    for src, dst in moves:
        if src.endswith(".py"):
            names[module_of(src)] = module_of(dst)
            slash[src] = dst
    for item in args.alias:
        old, _, new = item.partition("=")
        names[old] = new
    print(f"{len(moves)} move(s), {len(names)} module mapping(s)")
    for src, dst in moves:
        print(f"  {src} -> {dst}")
    if not args.apply:
        return 0
    for src, dst in moves:
        (root / dst).parent.mkdir(parents=True, exist_ok=True)
        subprocess.check_call(["git", "mv", src, dst], cwd=root)
        folder = (root / dst).parent
        while folder != root and not (folder / "__init__.py").exists():
            if folder.name in {"tests", "config"}:
                break
            (folder / "__init__.py").write_text("", encoding="utf-8")
            folder = folder.parent
    dotted, slashed = build_patterns(names, slash)
    changed = []
    for name in tracked_files(root):
        path = root / name
        original = path.read_text(encoding="utf-8")
        text, notes = rewrite_text(original, dotted, names, name.endswith(".py"))
        if slashed is not None:
            text, count = slashed.subn(lambda m: slash[m.group(0)], text)
            if count:
                notes.append(f"{count} file path(s)")
        if text != original:
            path.write_text(text, encoding="utf-8", newline="")
            changed.append(name)
            print(f"rewrote {name}: {', '.join(notes)}")
    python_changed = [n for n in changed if n.endswith(".py")]
    if python_changed:
        subprocess.call([sys.executable, "-m", "ruff", "format", *python_changed], cwd=root)
    update_baseline(root, names, slash, dotted, slashed)
    subprocess.call([sys.executable, str(HERE / "catalog.py"), "--refresh"], cwd=root)
    for src, dst in moves:
        if not dst.endswith(".py"):
            continue
        body = (root / dst).read_text(encoding="utf-8")
        if "__file__" in body or re.search(r"^\s*from \.", body, re.M):
            print(f"review location-dependent code: {dst}")
    leftovers = [old for old in names if old not in args.alias]
    if leftovers:
        pattern = "|".join(re.escape(o) for o in leftovers)
        out = subprocess.run(
            [
                "git",
                "grep",
                "-nE",
                f"(^|[^\\w.])({pattern})(\\W|$)",
                "--",
                "*.py",
                "*.ts",
                "*.json",
            ],
            cwd=root,
            capture_output=True,
            text=True,
        ).stdout
        if out:
            print("old module names still mentioned:")
            print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
