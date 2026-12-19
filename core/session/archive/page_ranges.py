# --------------------------------------------------------------------------
# Info      :   Read a bounded archive byte range and identify a page by its source revision.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-28
# Guide     :   A cursor is valid only for the checkpoint that produced it.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import BinaryIO

log = logging.getLogger("wittycode.turn_reads")


def read_body(stream: BinaryIO, size: int, *, phase: str) -> bytes:
    """Single instrumentable I/O boundary. Never log a session id or user content."""
    if type(size) is not int or size < 0:
        raise ValueError("Invalid history read length")
    start = stream.tell()
    data = stream.read(size)
    log.debug("%s: read %d bytes at %d", phase, len(data), start)
    return data


@dataclass(frozen=True)
class TurnCursor:
    key: str
    stamp: str
    end: int


def read_array(stream: BinaryIO, lo: int, hi: int) -> list:
    stream.seek(lo)
    return json.loads(b"[" + read_body(stream, hi - lo, phase="browse").rstrip(b",") + b"]")


PAGE_SIZE = 5
