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
from typing import Any


class ReadEvidence:
    """A request-local ledger; facts are exact excerpts, not model paraphrases."""

    def __init__(self) -> None:
        self._lines: dict[tuple[str, int], str] = {}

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
