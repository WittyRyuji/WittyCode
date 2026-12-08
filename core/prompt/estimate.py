# --------------------------------------------------------------------------
# Info      :   Estimate plain prompt text independently of compaction.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   This is an estimate, not a provider receipt or a hard dispatch ceiling.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations


def estimate_text(text: str) -> int:
    """Tokens of a text, on the high side: Latin text is about one token in 3.5 characters, any other character about one."""
    plain = len(text.encode("ascii", "ignore"))
    return int(plain / 3.5) + (len(text) - plain) + 1
