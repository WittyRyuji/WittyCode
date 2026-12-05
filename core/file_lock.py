# --------------------------------------------------------------------------
# Info      :   Share OS file-lock primitives without depending on a provider.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   The caller owns timeout, lifetime, and durable work inside the lock.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Cross-platform nonblocking locks for already opened files."""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any


try:  # Windows; the other branch is for running the tests elsewhere
    import msvcrt

    def try_lock(handle: Any) -> None:
        """Acquire a nonblocking interprocess lock on an open file."""

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)

    def unlock(handle: Any) -> None:
        """Release the lock on an open file."""

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)

except ImportError:  # pragma: no cover
    import fcntl

    def try_lock(handle: Any) -> None:
        """Acquire a nonblocking interprocess lock on an open file."""

        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def unlock(handle: Any) -> None:
        """Release the lock on an open file."""

        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@contextmanager
def transaction_lock(path: Path, *, busy_message: str, timeout: float = 65) -> Iterator[None]:
    """Serialize a short file transaction on its existing .lock name; call off the UI thread."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix(".lock").open("a+b") as stream:
        deadline = time.monotonic() + timeout
        while True:
            try:
                try_lock(stream)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(busy_message) from None
                time.sleep(0.05)
        try:
            yield
        finally:
            unlock(stream)
