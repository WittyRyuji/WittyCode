# --------------------------------------------------------------------------
# Info      :   Immutable, session-scoped tool output.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-15
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Immutable, session-scoped tool output. Model previews never replace the retained evidence.

References are content hashes, not paths. A reader can only access this session's files; links, corrupt content and
oversized files are refused. No automatic pruning: reaching a quota stops work instead of deleting recovery evidence.
"""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
import threading
from pathlib import Path

from core.error.base import WittyError
from core.prompt.estimate import estimate_text
from core.tool.registry import ToolError

RETAIN_TOKENS = 1000
"""A tool result estimated above this many tokens gets a full immutable copy here, and may later be masked
(``harness.mask``); a smaller one stays only in the conversation."""
PREVIEW_CHARS = 1200
"""What a session file keeps of a retained result's text (the copy holds all of it)."""
MAX_OUTPUT_BYTES = 16 * 1024 * 1024
MAX_SESSION_BYTES = 256 * 1024 * 1024
MAX_OUTPUTS = 4096
REFERENCE = re.compile(r"o-[0-9a-f]{64}\Z")

UNRETAINED = frozenset({"read_output", "recall_history"})
"""Call names whose result is never copied into this store. ``read_output`` only re-reads what is already retained
— a copy would store the same evidence twice — and a ``recall_history`` result is session-archive evidence
delivered under the turn's recall ledger: retaining it would let ``read_output`` re-serve the archive past the
budget (``outputs/session-context-recall-final.md`` §6.5). The observer's ``retain_output`` skips these names."""

NOT_REPLAYABLE = (
    "[This call's result was this session's archived original text, delivered under the turn's recall ledger "
    "and deliberately not retained; read_output cannot replay it.]"
)
"""What a ``recall_history`` outcome carries instead of its result when that result is large enough to be
retained: the observer keeps recovery evidence elsewhere, so a real reference is attached — to this note, never
to the archive text the ledger charged for."""


def retained(text: str) -> bool:
    """Whether a tool result is big enough to get a full copy (``RETAIN_TOKENS``)."""
    return estimate_text(text) > RETAIN_TOKENS


def hint(reference: str) -> str:
    return f'[Full tool output retained as {reference}; use read_output(reference="{reference}", offset=1, limit=2000) to read consecutive characters.]'


class OutputLimitError(WittyError, OSError):
    """An output cannot fit the store, independent of the disk's available space."""


class OutputStore:
    def __init__(self, root: Path):
        self.root = root
        self._lock = threading.Lock()

    def _safe_root(self) -> None:
        for path in (self.root, self.root.parent):
            try:
                linked = path.is_symlink() or bool(
                    getattr(path.lstat(), "st_file_attributes", 0) & 0x400
                )
            except FileNotFoundError:
                continue
            if linked:
                raise ToolError("tool.denied", "Output store links are not allowed.")

    def _path(self, reference: str) -> Path:
        self._safe_root()
        if not isinstance(reference, str) or REFERENCE.fullmatch(reference) is None:
            raise ToolError(
                "tool.arguments",
                "Invalid output reference; use read_output without a reference to list this session's outputs.",
            )
        path = self.root / (reference + ".txt")
        if path.is_symlink() or path.resolve().parent != self.root.resolve():
            raise ToolError("tool.denied", "Output links outside this session are not allowed.")
        return path

    def put(self, text: str) -> str:
        data = text.encode("utf-8")
        if len(data) > MAX_OUTPUT_BYTES:
            raise OutputLimitError(
                "harness.output.size", params={"limit": f"{MAX_OUTPUT_BYTES / 1024**2:g}"}
            )
        reference = "o-" + hashlib.sha256(data).hexdigest()
        with self._lock:
            self._safe_root()
            # Resolve existing parents. On Windows a concurrent first writer can otherwise
            # change realpath's spelling between the two containment checks.
            self.root.mkdir(parents=True, exist_ok=True)
            path = self._path(reference)
            if path.exists():
                self.read(reference)
                return reference
            files = list(self.root.glob("*.txt"))
            if len(files) >= MAX_OUTPUTS:
                raise OutputLimitError("harness.output.count", params={"limit": MAX_OUTPUTS})
            if sum(p.stat().st_size for p in files) + len(data) > MAX_SESSION_BYTES:
                raise OutputLimitError(
                    "harness.output.quota", params={"limit": f"{MAX_SESSION_BYTES / 1024**2:g}"}
                )
            fd, temp = tempfile.mkstemp(dir=self.root, suffix=".tmp")
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temp, path)
            finally:
                if os.path.exists(temp):
                    os.unlink(temp)
        return reference

    def delete(self) -> None:
        import shutil

        self._safe_root()
        if self.root.exists():
            shutil.rmtree(self.root)

    def read(self, reference: str) -> str:
        path = self._path(reference)
        try:
            with path.open("rb") as stream:
                data = stream.read(MAX_OUTPUT_BYTES + 1)
        except OSError as error:
            raise ToolError(
                "tool.output.unavailable",
                "Retained output is unavailable; it was not recreated or silently replaced.",
            ) from error
        if len(data) > MAX_OUTPUT_BYTES or "o-" + hashlib.sha256(data).hexdigest() != reference:
            raise ToolError(
                "tool.output.integrity",
                "Retained output failed its integrity check; do not rely on it.",
            )
        try:
            return data.decode("utf-8")
        except UnicodeError as error:
            raise ToolError(
                "tool.output.integrity", "Retained output is not valid text."
            ) from error

    def expand(self, items: list[dict], *, strict: bool = True) -> list[dict]:
        result = []
        expanded: dict[str, str] = {}
        unavailable: set[str] = set()
        for item in items:
            reference = (
                item.get("wc_output_ref") if item.get("type") == "function_call_output" else None
            )
            if reference:
                try:
                    if not isinstance(reference, str) or reference in unavailable:
                        raise ToolError(
                            "tool.arguments", "Invalid or unavailable output reference."
                        )
                    if reference not in expanded:
                        expanded[reference] = self.read(reference) + "\n" + hint(reference)
                    item = {**item, "output": expanded[reference]}
                except ToolError:
                    if strict:
                        raise
                    if isinstance(reference, str):
                        unavailable.add(reference)
                    item = {
                        **item,
                        "output": str(item.get("output") or "")
                        + "\n[Full retained output is unavailable or damaged.]",
                    }
            result.append(item)
        return result

    def listing(self, offset: int, limit: int) -> str:
        self._safe_root()
        refs = sorted(p.stem for p in self.root.glob("*.txt") if REFERENCE.fullmatch(p.stem))
        start = offset - 1
        page = refs[start : start + min(limit, 100)]
        return (
            "\n".join(page)
            + f"\n[Outputs {start + 1}-{start + len(page)} of {len(refs)}; offset={start + len(page) + 1} continues the list.]"
        )
