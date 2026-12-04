# --------------------------------------------------------------------------
# Info      :   Note size limits and title matching shared by import preview and memory writes.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import difflib
import re

MAX_TITLE = 80
MAX_TEXT = 2000
MAX_TAGS = 8
MAX_TAG = 24
SIMILAR_TITLE = 0.9


def normalize_title(title: str) -> str:
    return re.sub(r"[\W_]+", "", title).lower()


def same_subject(a: str, b: str) -> bool:
    """Whether two normalized titles are the same title, give or take a typo or a plural ("Step 1" and "Step 2" are not)."""
    if re.findall(r"\d+", a) != re.findall(r"\d+", b):
        return False
    return a == b or difflib.SequenceMatcher(None, a, b).ratio() >= SIMILAR_TITLE
