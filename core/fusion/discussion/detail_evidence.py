# --------------------------------------------------------------------------
# Info      :   Validate evidence against lines actually returned by one detail-seat request.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-09
# Guide     :   Use the owning subsystem to bind this module to a project or turn.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Validate evidence against lines actually returned by one detail-seat request.

The caller owns the ledger and must add entries only after a successful, authorized
read has returned the complete line to the model.  A new ledger is needed for
each question; dependency receipts and search results are not read evidence.
"""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from pathlib import PurePosixPath
import os
from typing import Any


class ReadEvidence:
    """A request-local ledger; facts are exact excerpts, not model paraphrases."""

    def __init__(self) -> None:
        self._lines: dict[tuple[str, int], str] = {}
        self._coverage: dict[str, dict[str, Any]] = {}

    def next_query_id(self) -> str:
        return f"q{len(self._coverage) + 1}"

    def record_coverage(self, record: dict[str, Any]) -> None:
        self._coverage[record["query_id"]] = deepcopy(record)

    def coverage(self, query_id: str | None) -> dict[str, Any] | None:
        record = self._coverage.get(query_id)
        return deepcopy(record) if record is not None else None

    def verified_negative(self, candidates: Any) -> list[dict[str, Any]]:
        """Negative receipts quote host-owned complete coverage, not invented line citations."""
        if not isinstance(candidates, list):
            return []
        accepted = []
        for candidate in candidates:
            if not isinstance(candidate, Mapping):
                continue
            record = self._coverage.get(candidate.get("query_id"))
            if (
                record is None
                or not record["complete"]
                or record["truncated"]
                or record["uncovered_subdirs"]
            ):
                continue
            kind = candidate.get("kind")
            if kind == "no_match":
                if record["operation"] not in ("search", "search_under") or record["matches"]:
                    continue
            elif kind == "absent":
                target = candidate.get("target")
                if not isinstance(target, str) or not target or "\\" in target or ":" in target:
                    continue
                path = PurePosixPath(target)
                if path.is_absolute() or ".." in path.parts or path.as_posix() != target:
                    continue
                folded = os.path.normcase(target)
                if (
                    record["operation"] != "tree"
                    or target == "."
                    or any(
                        os.path.normcase(name) == folded
                        or os.path.normcase(name).startswith(folded + os.sep)
                        for name in record["paths"]
                    )
                ):
                    continue
                under = os.path.normcase(record["under"])
                if under != "." and not folded.startswith(under + os.sep):
                    continue
            else:
                continue
            proof = {
                key: deepcopy(value)
                for key, value in record.items()
                if key not in ("paths", "searched_paths", "after")
            }
            accepted.append(
                {
                    **proof,
                    "kind": kind,
                    **({"target": candidate["target"]} if kind == "absent" else {}),
                }
            )
        return accepted

    def record(self, path: str, line: int, text: str) -> None:
        if not isinstance(path, str) or not path or type(line) is not int or line < 1:
            raise ValueError("invalid evidence location")
        if not isinstance(text, str):
            raise ValueError("invalid evidence text")
        self._lines[path, line] = text

    def verified(self, candidates: Any) -> list[dict[str, Any]]:
        """Keep only exact, nonempty line excerpts from this ledger."""
        if not isinstance(candidates, list):
            return []
        accepted: list[dict[str, Any]] = []
        seen: set[tuple[str, int, str]] = set()
        for candidate in candidates:
            if not isinstance(candidate, Mapping):
                continue
            path, line, fact = (candidate.get(key) for key in ("path", "line", "fact"))
            if (
                not isinstance(path, str)
                or type(line) is not int
                or not isinstance(fact, str)
                or not fact.strip()
                or self._lines.get((path, line)) != fact
            ):
                continue
            key = (path, line, fact)
            if key not in seen:
                accepted.append({"path": path, "line": line, "fact": fact})
                seen.add(key)
        return accepted
