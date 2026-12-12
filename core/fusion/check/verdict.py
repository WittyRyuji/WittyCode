# --------------------------------------------------------------------------
# Info      :   A check's verdict: read from its answer, with who checked whom and their indices.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-08
# Guide     :   Pure apart from reading the local model profiles.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""A check's verdict: read from its answer, with who checked whom and their intelligence indices.

A Runner or QualitySampler ends its answer with ``{"status": "passed" | "failed", "result": "…"}``; there is no third
status. The formal result of the check carries it as ``review``: the status, the reviewer's and the author's model and
index (Main weighs a verdict from a weaker model accordingly), and the result, kept to ``RESULT_TOKENS``.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from core.fusion.reference import profiles
from core.prompt.estimate import estimate_text

RESULT_TOKENS = 1_000
STATUSES = ("passed", "failed")
_OBJECT = re.compile(r"\{[^{}]*\"status\"[^{}]*\}", re.S)


def verdict(answer: str) -> dict[str, str] | None:
    """The last well-formed verdict object in ``answer``, or ``None``."""
    for text in reversed(_OBJECT.findall(answer or "")):
        try:
            data = json.loads(text)
        except ValueError:
            continue
        result = data.get("result")
        if data.get("status") in STATUSES and isinstance(result, str) and result.strip():
            return {"status": data["status"], "result": result.strip()}
    return None


def _clip(text: str) -> str:
    while estimate_text(text) > RESULT_TOKENS:
        text = text[: max(1, int(len(text) * 0.9))]
    return text


def _index(root: Path | None, model: str) -> float | None:
    if not model or root is None:
        return None
    try:
        return (profiles.load(root, model) or {}).get("score")
    except ValueError:
        return None


def _name(model: str) -> str:
    return model.rsplit(":", 1)[-1] if model else ""


def review(
    kind: str, found: dict[str, str], *, model: str, author: str, root: Path
) -> dict[str, Any]:
    """The ``review`` field of a check's formal result."""
    return {
        "kind": kind,
        "status": found["status"],
        "model": _name(model),
        "iindex": _index(root, model),
        "author_model": _name(author),
        "author_iindex": _index(root, author),
        "result": _clip(found["result"]),
    }
