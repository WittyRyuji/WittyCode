# --------------------------------------------------------------------------
# Info      :   Inventory executable tests and map the completion plan to concrete checks.
# Author    :   WittyCode contributors
# Date      :   2026-12-10
# Guide     :   --refresh updates the inventory only; --complete is the final acceptance gate.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Test inventory and honest requirement coverage, independent of pytest collection."""

from __future__ import annotations

import argparse
import ast
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CATALOG = ROOT / "tests" / "catalog.json"
REQUIREMENTS = (
    *(f"F{i}" for i in range(1, 18)),
    *(f"P{i}" for i in range(1, 11)),
    "E",
    "LZ",
    "I",
    "U",
    "U1",
    "U2",
    "R",
    "D",
)


def inventory(root: Path) -> dict[str, list[str]]:
    """List actual test definitions and check scripts without executing user or model code."""

    names = (
        subprocess.check_output(
            [
                "git",
                "ls-files",
                "-z",
                "--cached",
                "--others",
                "--exclude-standard",
                "--",
                "tests",
                "desktop/frontend/check",
                "desktop/ui/tests",
                "scripts",
            ],
            cwd=root,
        )
        .decode("utf-8")
        .split("\0")
    )
    result = {}
    for name in sorted(set(names)):
        path = root / name
        if not path.is_file():
            continue
        if name.startswith("tests/") and path.name.startswith("test_") and path.suffix == ".py":
            tree = ast.parse(path.read_text(encoding="utf-8-sig"))
            cases = []
            for node in tree.body:
                if isinstance(
                    node, (ast.FunctionDef, ast.AsyncFunctionDef)
                ) and node.name.startswith("test_"):
                    cases.append(node.name)
                elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
                    cases.extend(
                        f"{node.name}::{method.name}"
                        for method in node.body
                        if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef))
                        and method.name.startswith("test_")
                    )
            result[name] = sorted(cases)
        elif (
            name.startswith("desktop/frontend/check/")
            and (path.name.startswith("check") or ".test." in path.name or path.name == "unit.mjs")
            and path.suffix in (".mjs", ".ts")
            or name.startswith("scripts/check_")
            and path.suffix == ".py"
            or name.startswith("desktop/ui/tests/")
            and name.endswith(".test.ts")
        ):
            result[name] = ["script"]
    return result


def validate(data: dict, actual: dict[str, list[str]], *, complete: bool = False) -> list[str]:
    """Verify real selectors, full inventory and explicitly unfinished plan requirements."""

    problems = []
    if data.get("inventory") != actual:
        problems.append("Test inventory is stale; run dev-tool/architecture/catalog.py --refresh")
    requirements = data.get("requirements", {})
    for key in REQUIREMENTS:
        row = requirements.get(key)
        if not isinstance(row, dict):
            problems.append(f"Requirement {key} is missing")
            continue
        cases = row.get("cases", [])
        if complete and (row.get("state") != "verified" or not cases):
            problems.append(f"Requirement {key} has no completed verification")
        for case in cases:
            file, _, selector = case.partition("::")
            if file not in actual or (selector and selector not in actual[file]):
                problems.append(f"Requirement {key} names a missing check: {case}")
    return problems


def main() -> int:
    """Refresh reproducible inventory or validate it as part of local and CI checks."""

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--complete", action="store_true")
    options = parser.parse_args()
    data = json.loads(CATALOG.read_text(encoding="utf-8"))
    actual = inventory(ROOT)
    if options.refresh:
        data["inventory"] = actual
        CATALOG.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    problems = validate(data, actual, complete=options.complete)
    for problem in problems:
        print(problem)
    pending = [key for key, value in data["requirements"].items() if value["state"] != "verified"]
    print(
        json.dumps(
            {
                "files": len(actual),
                "python_definitions": sum(
                    len(cases) for cases in actual.values() if cases != ["script"]
                ),
                "check_scripts": sum(cases == ["script"] for cases in actual.values()),
                "pending_requirements": pending,
                "errors": len(problems),
            }
        )
    )
    return int(bool(problems))


if __name__ == "__main__":
    raise SystemExit(main())
