# --------------------------------------------------------------------------
# Info      :   Resolve native segments of a logical conversation without opening a backend.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Keep persisted row identifiers compatible with existing sessions.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from collections.abc import Mapping


CHATGPT_ROW_PREFIX = "cg:"
ROW_PREFIXES = {"devin": "dv:", "chatgpt": CHATGPT_ROW_PREFIX, "factory": "fy:"}


def row_id(engine: str, native: str) -> str:
    return ROW_PREFIXES[engine] + native


def resolve(links: Mapping[str, str], row: str) -> str:
    seen = set()
    while row in links and row not in seen:
        seen.add(row)
        row = links[row]
    return row


def aliases(links: Mapping[str, str], head: str) -> tuple[str, ...]:
    return tuple(key for key in links if resolve(links, key) == head)


def relink(links: Mapping[str, str], old: str, new: str) -> dict[str, str]:
    """Return one new head. Re-entering an earlier segment must not create a cycle."""
    if not old or not new or resolve(links, old) != old:
        raise ValueError("The source is not the current session segment")
    if resolve(links, new) != old and (new in links or new in links.values()):
        raise ValueError("The candidate belongs to another conversation")
    result = dict(links)
    for key in (*aliases(links, old), old):
        if key != new:
            result[key] = new
    result.pop(new, None)
    return result
