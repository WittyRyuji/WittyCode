# --------------------------------------------------------------------------
# Info      :   Build a byte-offset index for one immutable session checkpoint.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Takes compact JSON data and its file stamp; never opens a file or renders a turn.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import json
from typing import Any


def encoded(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def build_index(sid: str, raw: dict, stamp: str) -> dict | None:
    """Describe the exact persisted UTF-8 byte ranges; reject inconsistent snapshots."""
    spans = {}
    pos = 1
    for name, value in raw.items():
        pos += len(encoded(name)) + 1
        if name in ("turns", "items", "tools"):
            pos += 1
            offsets = {} if name == "tools" else []
            for i, entry in enumerate(value):
                pos += bool(i)
                if name == "tools":
                    pos += len(encoded(entry)) + 1
                    start = pos
                    pos += len(encoded(value[entry]))
                    offsets[entry] = [start, pos]
                else:
                    start = pos
                    pos += len(encoded(entry))
                    offsets.append([start, pos])
            spans[name] = offsets
            pos += 1
        else:
            pos += len(encoded(value))
        pos += 1
    if pos != int(stamp.rsplit(":", 1)[1]):
        return None
    starts = [t["start"] for t in raw["turns"]]
    if any(
        type(n) is not int or not 0 <= n < len(raw["items"]) for n in starts
    ) or starts != sorted(set(starts)):
        return None
    if not starts and raw["items"]:
        starts = [0]
    items = spans.pop("items")
    spans["bodies"] = [
        [items[n][0], items[end - 1][1]] for n, end in zip(starts, starts[1:] + [len(items)])
    ]
    fusion = raw.get("fusion", {})
    origin = raw.get("origin", {})
    meta = {
        k: raw.get(k)
        for k in (
            "project",
            "title",
            "model",
            "mode",
            "reasoning",
            "autonomy",
            "usage",
            "usage_models",
            "plan",
            "context_used",
            "created_at",
            "modified_at",
        )
    }
    meta.update(
        fusion=bool(fusion) and fusion.get("enabled", True),
        experts=fusion.get("agents", []),
        owner=origin.get("fusionOwner", sid),
        origin={k: origin.get(k) for k in ("app", "parent", "expert", "generation")},
    )
    return {"key": sid, "stamp": stamp, "meta": meta, **spans}
