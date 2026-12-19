# --------------------------------------------------------------------------
# Info      :   Resolve native segments of a logical conversation without opening a backend.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Keep persisted row identifiers compatible with existing sessions.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from collections.abc import Mapping
from dataclasses import dataclass


from core.provider.sources import OWN_ENGINE, ROW_PREFIXES, runtime_engine

CHATGPT_ROW_PREFIX = ROW_PREFIXES[OWN_ENGINE]


def row_id(engine: str, native: str) -> str:
    return ROW_PREFIXES[runtime_engine(engine)] + native


def resolve(links: Mapping[str, str], row: str) -> str:
    seen = set()
    while row in links and row not in seen:
        seen.add(row)
        row = links[row]
    return row


def aliases(links: Mapping[str, str], head: str) -> tuple[str, ...]:
    return tuple(key for key in links if resolve(links, key) == head)


@dataclass(frozen=True)
class SavedAddress:
    """The published segments of one saved conversation, independent of unrelated links."""

    row: str
    predecessors: tuple[str, ...]

    @classmethod
    def capture(cls, links: Mapping[str, str], ident: str) -> "SavedAddress":
        row = resolve(links, ident)
        return cls(row, tuple(sorted(aliases(links, row))))

    def current(self, links: Mapping[str, str]) -> bool:
        return self == self.capture(links, self.row)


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
