# --------------------------------------------------------------------------
# Info      :   Tool schemas and fixed rules for the Fusion route, brief, report and checks.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-19
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Tool schemas and fixed rules for the Fusion route, brief, report and checks."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any


from core.fusion.catalog.identity import WORK_ITEM_ROLES, load

_IDENTITIES = load(None)
_MAX_WORKSTREAM = 160
_MAX_PATHS = 128
_MAX_BRIEF_TEXT = 50_000
_MAX_BRIEF_BUDGET = 1_000_000
REPORT_TOKENS = 2000
_STATUSES = ("done", "concerns", "needs_context", "blocked")
_DESTINATIONS = ("self", "coder", "split")
_CHECKS: dict[str, tuple[str, ...]] = {
    "self_check": (),
    "runner": ("runner",),
    "runner_and_sampler": ("runner", "sampler"),
}

REPORT_PARAMETERS: dict[str, Any] = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": list(_STATUSES)},
        "summary": {
            "type": "string",
            "minLength": 1,
            "description": "What changed or was found. Use at most 2,000 tokens for summary and notes together.",
        },
        "evidence": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Evidence pointers, paths and commands with their outcomes; use an empty array if none.",
        },
        "notes": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Lessons worth keeping; use an empty array if none.",
        },
        "ratings": {
            "type": "array",
            "description": "Rate each supplied record once; use an empty array if none.",
            "items": {
                "type": "object",
                "properties": {
                    "record": {"type": "string"},
                    "score": {"type": "integer", "enum": [-1, 0, 1]},
                    "reason": {
                        "type": "string",
                        "description": "One sentence for -1 or 1; may be omitted or empty for 0.",
                    },
                },
                "required": ["record"],
            },
        },
    },
    "required": [],
}
ROUTE_PARAMETERS: dict[str, Any] = {
    "type": "object",
    "properties": {
        "destination": {
            "type": "string",
            "enum": list(_DESTINATIONS),
            "description": "Do the work yourself, give it to one Coder, or split it into independent deliverables.",
        },
        "reason": {
            "type": "string",
            "minLength": 1,
            "description": "Why this destination fits the work.",
        },
        "verification": {
            "type": "string",
            "enum": list(_CHECKS),
            "description": "How the result will be checked.",
        },
        "items": {
            "type": "array",
            "maxItems": 16,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "id": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": 64,
                        "description": "Stable work-item id that dependencies and later routes refer to.",
                    },
                    "workstream": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": _MAX_WORKSTREAM,
                        "description": "The workstream this item binds; a delegation of the same workstream and role uses it.",
                    },
                    "role": {"type": "string", "enum": ["worker", "light"]},
                    "score": {
                        "type": "number",
                        "description": "Decimal score in 0..1: at or under the low gate the item seats the light model (L3), at or over the high gate the main model (L1), otherwise the worker model (L2).",
                    },
                    "reason": {
                        "type": "string",
                        "minLength": 1,
                        "description": "Why this item deserves its score.",
                    },
                    "paths": {
                        "type": "array",
                        "items": {"type": "string", "minLength": 1},
                        "maxItems": _MAX_PATHS,
                        "description": "Frozen write scope: delegated write paths must stay inside these.",
                    },
                    "deps": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Ids of items that must finish first.",
                    },
                    "acceptance": {
                        "type": "string",
                        "description": "Frozen acceptance summary kept with the item.",
                    },
                    "new_facts": {
                        "type": "string",
                        "minLength": 1,
                        "description": "Evidence of facts learned after the item froze; required before a frozen item's score may be re-estimated. Only score and reason may change, and only while the workstream has no owner.",
                    },
                },
                "required": ["id", "workstream", "role", "score", "reason"],
            },
            "description": f"One frozen item per write workstream. Set role to {WORK_ITEM_ROLES}. "
            "Use score, not the plan's n; omit N and seat. Omit items if the validated plan supplies them. "
            "Repeat unchanged even if preference moves; new_facts may update only score and reason before assignment. "
            'Example: {"id":"w1","workstream":"Rename","role":"worker","score":0.5,"reason":"Local change","paths":["src"]}',
        },
    },
    "required": ["destination", "reason", "verification"],
}
REPORT_DECLARATION: dict[str, Any] = {
    "name": "submit_report",
    "description": "Return status, summary, verifiable evidence and optional notes for Main.",
    "parameters": {
        **REPORT_PARAMETERS,
        "properties": {k: v for k, v in REPORT_PARAMETERS["properties"].items() if k != "ratings"},
    },
}
ROUTE_DECLARATION: dict[str, Any] = {
    "name": "submit_route",
    "description": "Choose a destination and verification depth before editing or delegating writes.",
    "parameters": ROUTE_PARAMETERS,
}
CHOOSE_MAP_DECLARATION: dict[str, Any] = {
    "name": "choose_map_location",
    "description": "Explicitly choose where to keep the project map. Unconfigured maps stay local; delegations never ask for a location.",
    "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
}
UPDATE_MAP_DECLARATION: dict[str, Any] = {
    "name": "update_map_entry",
    "description": "Refine one module of the project map: its paths, what it is responsible for and how it is implemented (not tests or pitfalls).",
    "parameters": {
        "type": "object",
        "properties": {
            "module": {
                "type": "string",
                "description": "The module's name as the map lists it; a new name adds a module.",
            },
            "paths": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Project-relative paths of the module; leave empty to keep them.",
            },
            "role": {
                "type": "string",
                "description": "What the module is responsible for, in one or two sentences; leave empty to keep it.",
            },
            "method": {
                "type": "string",
                "description": "How it is implemented, in one or two sentences; leave empty to keep it.",
            },
            "traits": {
                "type": "string",
                "description": "Not a field of the module: the one text of engineering traits of the whole project, which this replaces. Leave empty to keep it. To change only this, use module 'traits'.",
            },
        },
        "required": ["module"],
        "additionalProperties": False,
    },
}
RATE_PARAMETERS: dict[str, Any] = {
    "type": "object",
    "properties": {
        "ratings": {
            "type": "array",
            "description": "Optional explicit feedback for any subset of the records read this turn; use an empty array for none.",
            "items": {
                "type": "object",
                "properties": {
                    "record": {"type": "string"},
                    "score": {"type": "integer", "enum": [-1, 0, 1]},
                    "reason": {
                        "type": "string",
                        "description": "One sentence for -1 or 1; may be empty for 0.",
                    },
                },
                "required": ["record", "score", "reason"],
            },
        }
    },
    "required": ["ratings"],
}
RATE_DECLARATION: dict[str, Any] = {
    "name": "rate_records",
    "description": "Optionally rate any subset of the Fusion Drive records you read in this turn: 1 helped, 0 made no difference, -1 was wrong or harmful.",
    "parameters": RATE_PARAMETERS,
}


@dataclass(frozen=True, slots=True)
class Report:
    status: str
    summary: str
    evidence: tuple[str, ...]
    notes: tuple[str, ...]
    ratings: tuple[dict[str, Any], ...]


@dataclass(frozen=True, slots=True)
class Route:
    destination: str
    reason: str
    verification: str
    items: tuple[dict[str, Any], ...] = ()


def _nonempty(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _ratings(
    ratings: Any, used: Sequence[str], *, report: bool = False
) -> tuple[dict[str, tuple[int, str]], list[str]]:
    """Rating entries for the records in ``used``. ``report`` allows a report to omit the reason of a neutral score."""
    eligible = dict.fromkeys(used)
    valid: dict[str, tuple[int, str]] = {}
    seen: set[str] = set()
    problems: list[str] = []
    if not isinstance(ratings, (list, tuple)):
        problems.append("Provide a ratings array, even if it is empty.")
        ratings = ()
    for item in ratings:
        record = item.get("record") if isinstance(item, Mapping) else None
        if not _nonempty(record):
            problems.append("Each rating needs a non-empty record string.")
            continue
        if record not in eligible:
            continue  # Only supplied records can affect quality.
        if record in seen:
            valid.pop(record, None)
            problems.append(f"Rate record {record!r} only once.")
            continue
        seen.add(record)
        score, reason = item.get("score"), item.get("reason")
        if type(score) is not int or score not in (-1, 0, 1):
            problems.append(f"Rating for {record!r} must use a score of -1, 0 or 1.")
        elif score != 0 and not _nonempty(reason):
            problems.append(f"A score of -1 or 1 for {record!r} needs a reason.")
        elif reason is None and report and "reason" not in item:
            valid[record] = (
                score,
                "",
            )  # Only a report may omit the reason of a neutral score; an explicit null is invalid.
        elif not isinstance(reason, str):
            problems.append(
                f"Rating for {record!r} needs a reason string (empty is fine for score 0)."
            )
        else:
            valid[record] = score, reason.strip()
    return valid, problems


def parse_ratings(
    args: Mapping[str, Any], used: Sequence[str]
) -> tuple[dict[str, tuple[int, str]], tuple[str, ...]]:
    """The main agent's ratings of the records it read, under the same rules as the ratings of a report."""
    if not isinstance(args, Mapping):
        return {}, ("Provide the ratings as an object.",)
    raw = args.get("ratings")
    valid, problems = _ratings(raw, used)
    if isinstance(raw, (list, tuple)):
        eligible = set(used)
        unknown = any(
            isinstance(item, Mapping)
            and _nonempty(item.get("record"))
            and item.get("record") not in eligible
            for item in raw
        )
        if unknown:
            problems.append("Only records read in this turn can be rated.")
    return valid, tuple(problems)


SELF_EDITS = 2
"""How many edits the main agent may make itself in one user turn. More is multi-step work, and that goes to a Coder."""
