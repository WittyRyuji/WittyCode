# --------------------------------------------------------------------------
# Info      :   Project the facts of one settled worker attempt into its formal result.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Assistant text is an answer, not a tool receipt. Never credit an earlier or ambiguous edit.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import json
from collections import Counter

from core.prompt.history import CANDIDATE
from core.fusion.team.host import SavedHistory


def confirmed_reads(saved: SavedHistory, start: int) -> set[str]:
    """Paths read through a completed dedicated tool in this review's own attempt."""
    counts = Counter(i.get("call_id") for i in saved.items if i.get("type") == "function_call")
    paths = {}
    read = set()
    for item in saved.items[start:]:
        key = item.get("call_id")
        if not key or counts[key] != 1:
            continue
        if item.get("type") == "function_call" and item.get("name") == "read_file":
            try:
                args = json.loads(item.get("arguments") or "{}")
            except (TypeError, ValueError):
                continue
            if isinstance(args, dict) and isinstance(args.get("file_path"), str):
                paths[key] = args["file_path"].replace("\\", "/")
        elif item.get("type") == "function_call_output" and key in paths:
            if saved.tools.get(key, {}).get("status") == "done" and item.get("output"):
                read.add(paths.pop(key))
    return read


def evidence(
    saved: SavedHistory, start: int, registry
) -> tuple[str, list[str], list[str], list[str], list[str]]:
    """The answer, confirmed writes, unconfirmed edits, and refused steps (a refused step is the step's
    failure, not the result's: the result is judged by what was delivered)."""
    if start < 0 or start >= len(saved.items):
        return "", [], [], [], []
    counts = Counter(
        item.get("call_id") for item in saved.items if item.get("type") == "function_call"
    )
    pending, wrote, remaining, refused, paths = {}, [], [], [], []
    answer = ""
    for item in saved.items[start:]:
        kind, ident = item.get("type"), item.get("call_id")
        if kind == "message" and item.get("role") == "assistant" and not item.get(CANDIDATE):
            answer = " ".join(
                c["text"]
                for c in item.get("content", [])
                if isinstance(c, dict) and isinstance(c.get("text"), str)
            ).strip()
        elif kind == "function_call" and ident:
            pending[ident] = item
        elif kind == "function_call_output" and (call := pending.pop(ident, None)) is not None:
            name = call.get("name")
            spec = registry.get(name) if registry is not None else None
            status = saved.tools.get(ident, {}).get("status") if counts[ident] == 1 else None
            output = str(item.get("output", ""))[:160]
            if status in ("error", "cancelled") and output.startswith("Refused"):
                refused.append(f"Refused {name}: {output}")
            elif spec is not None and spec.kind == "edit":
                if status != "done":
                    remaining.append(f"Unconfirmed {name}: {status or 'missing receipt'}")
                    continue
                if "wc_native" in call:
                    # ACP display names can match our tools; only a changed artifact proves delivery.
                    continue
                try:
                    args = json.loads(call.get("arguments") or "{}")
                except (TypeError, ValueError):
                    args = None
                path = args.get("file_path") if isinstance(args, dict) else None
                wrote.append(f"{name} {path}" if path else str(name))
                confirmed = [
                    diff["path"]
                    for diff in saved.tools.get(ident, {}).get("diffs", [])
                    if isinstance(diff.get("path"), str)
                ]
                paths.extend(confirmed or ([path] if isinstance(path, str) else []))
    for call in pending.values():
        if registry and (spec := registry.get(call.get("name"))) and spec.kind == "edit":
            remaining.append(f"Unconfirmed {call.get('name')}: missing receipt")
    return answer, wrote, remaining, refused, list(dict.fromkeys(paths))
