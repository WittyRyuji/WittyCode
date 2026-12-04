# --------------------------------------------------------------------------
# Info      :   Classify untrusted path strings before any operating-system lookup.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Shared by file tools and Git metadata inspection; do not stat or resolve input here.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import re

_REMOTE_PATH = re.compile(r"[\\/]{2}")


def unquoted(raw: str) -> str:
    """The raw argument without the quotes a model sometimes leaves around it."""
    text = raw.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        text = text[1:-1].strip()
    return text


def is_remote_path(raw: str) -> bool:
    """Does ``raw`` name a network share (``\\\\host\\share``, ``\\\\?\\UNC\\...``) or a device (``\\\\.\\PhysicalDrive0``)?

    Purely lexical, and asked before anything resolves, stats or opens the path: Windows connects to the other machine
    (and authenticates as this account) while resolving a UNC path, so it must not happen on the way to asking the
    user whether the tool may run at all.
    """
    return _REMOTE_PATH.match(unquoted(raw)) is not None
