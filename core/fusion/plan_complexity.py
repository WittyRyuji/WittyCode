# --------------------------------------------------------------------------
# Info      :   Validate evidence-backed plan scope and calculate the whole-plan complexity.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-09
# Guide     :   Use the owning subsystem to bind this module to a project or turn.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Validate evidence-backed plan scope and calculate the whole-plan complexity."""

import math
from pathlib import PurePosixPath

from core.fusion.job_store import DomainError


def calculate(detail, tasks, verified_sources, quality):
    def fail(message):
        raise DomainError(400, message)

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

    def source(row):
        ref = row.get("source")
        if (
            not isinstance(ref, dict)
            or set(ref) != {"path", "line"}
            or not isinstance(ref["path"], str)
            or type(ref["line"]) is not int
            or (ref["path"], ref["line"]) not in verified_sources
        ):
            fail("Every detail item requires a verified source path and line")

    files, relations, acceptance = set(), set(), set()
    for row in detail["files"]:
        if not isinstance(row, dict) or set(row) != {"path", "source"}:
            fail("File detail requires path and source")
        source(row)
        files.add(path(row["path"]))
    for row in detail["relations"]:
        if not isinstance(row, dict) or set(row) != {"caller", "callee", "source"}:
            fail("Relation detail requires caller, callee and source")
        source(row)
        pair = (text(row["caller"]), text(row["callee"]))
        if pair[0] == pair[1]:
            fail("Relations must cross modules")
        relations.add(pair)
    for row in detail["acceptance"]:
        if not isinstance(row, dict) or set(row) != {"object", "condition", "source"}:
            fail("Acceptance detail requires object, condition and source")
        source(row)
        acceptance.add((text(row["object"]), text(row["condition"])))
    if not acceptance:
        fail("Evidence-backed acceptance conditions are required")
    for task in tasks:
        for value in task["paths"]:
            if path(value) not in files:
                fail("Task paths must be exact files in complexity_detail")
    if type(quality) is not int or not 0 <= quality <= 100:
        fail("Invalid trusted quality preference")
    n, x, y = len(files), 1 + len(relations), len(acceptance)
    if not files:
        # A verified read-only deliverable has an empty write scope, not a zero difficulty score.
        if not tasks or relations or any(t.get("outputs") or not t.get("inputs") for t in tasks):
            fail("A read-only plan requires verified inputs, no changes and no outputs")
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
