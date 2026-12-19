# --------------------------------------------------------------------------
# Info      :   Load the single reason-code catalog and render its reference documentation.
# Author    :   WittyCode contributors
# Date      :   2026-12-10
# Guide     :   python -m core.error.codes --write-doc regenerates docs/error-codes.md.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""One source of truth for stable error status, keys, parameters and default English."""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from string import Formatter
from typing import Mapping

SOURCE = Path(__file__).with_name("codes.json")


@dataclass(frozen=True, slots=True)
class ErrorCode:
    """Immutable machine contract for one failure reason."""

    reason: str
    code: int
    domain: str
    params: tuple[str, ...]
    message: str

    @property
    def key(self) -> str:
        """The desktop catalog key, derived rather than separately maintained."""

        return "error." + self.reason


@cache
def load() -> Mapping[str, ErrorCode]:
    """Validate the checked-in definitions before exposing them to producers."""

    raw = json.loads(SOURCE.read_text(encoding="utf-8"))
    result = {}
    for reason, row in raw.items():
        if not re.fullmatch(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+", reason):
            raise ValueError("Invalid error reason")
        fields = {name for _, name, _, _ in Formatter().parse(row["message"]) if name}
        if (
            type(row["code"]) is not int
            or not 400 <= row["code"] <= 599
            or fields != set(row["params"])
        ):
            raise ValueError(f"Invalid error definition: {reason}")
        result[reason] = ErrorCode(
            reason, row["code"], row["domain"], tuple(row["params"]), row["message"]
        )
    return result


def reference() -> str:
    """Render a deterministic reference used by both documentation and its consistency test."""

    rows = [
        "# Error codes",
        "",
        "Generated from `core/error/codes.json`; do not edit this table by hand.",
        "",
        "| Reason | Code | Domain | Localization key | Parameters | Default English |",
        "|---|---|---|---|---|---|",
    ]
    rows.extend(
        f"| `{code.reason}` | {code.code} | {code.domain} | `{code.key}` | {', '.join(code.params) or '—'} | {code.message} |"
        for code in sorted(load().values(), key=lambda item: item.reason)
    )
    return "\n".join(rows) + "\n"


def main() -> int:
    """Generate the error reference without reading application settings or credentials."""

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write-doc", action="store_true")
    options = parser.parse_args()
    text = reference()
    if options.write_doc:
        (SOURCE.parents[2] / "docs" / "error-codes.md").write_text(text, encoding="utf-8")
    else:
        print(text, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
