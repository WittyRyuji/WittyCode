# --------------------------------------------------------------------------
# Info      :   Lend checked video descriptors to the private Electron media transport.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-03
# Guide     :   No path crosses the bridge; reads are bounded and belong to a live lease.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Video byte sources for Chromium's native decoder."""

from __future__ import annotations

import asyncio
import base64
import os
import stat
from dataclasses import dataclass
from pathlib import Path
from secrets import token_hex
from threading import Lock
from typing import Any, BinaryIO

from desktop.ui.media.files import INLINE_VIDEO_BYTES, FileProblem, InlineVideoSource

_CHUNK_BYTES = 256 * 1024
_POSTER_SECONDS = 12
_TYPES = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mov": "video/quicktime",
    ".3gp": "video/3gpp",
    ".webm": "video/webm",
    ".mkv": "video/x-matroska",
    ".avi": "video/x-msvideo",
    ".wmv": "video/x-ms-wmv",
    ".mpg": "video/mpeg",
    ".mpeg": "video/mpeg",
    ".ogv": "video/ogg",
    ".ts": "video/mp2t",
    ".m2ts": "video/mp2t",
}


@dataclass(frozen=True, slots=True)
class _Lease:
    file: BinaryIO
    size: int
    mime: str
    deadline: asyncio.TimerHandle | None


class VideoFiles:
    """Keep at most one static-poster lease and one interactive lease."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._leases: dict[str, _Lease] = {}
        self._poster = ""
        self._player = ""

    def open(self, path: str, *, poster: bool = False) -> dict[str, str]:
        """Duplicate the inline descriptor, never reopening its display path."""

        if poster:
            self._retire(self._poster)
        else:
            self.close_player()
        inline = isinstance(path, InlineVideoSource)
        mime = _TYPES.get(Path(path).suffix.lower())
        if mime is None:
            raise FileProblem("media.video.format")
        try:
            if inline:
                file = os.fdopen(os.dup(path.file.fileno()), "rb", buffering=0)
            else:
                file = Path(path).open("rb", buffering=0)
        except OSError as error:
            raise FileProblem("media.video.read") from error
        try:
            info = os.fstat(file.fileno())
            if (
                not stat.S_ISREG(info.st_mode)
                or not 0 < info.st_size < 2**53
                or (inline and info.st_size > INLINE_VIDEO_BYTES)
            ):
                raise FileProblem("media.video.local")
            key = token_hex(24)
            timer = (
                asyncio.get_running_loop().call_later(_POSTER_SECONDS, self._retire, key)
                if poster
                else None
            )
            with self._lock:
                self._leases[key] = _Lease(file, info.st_size, mime, timer)
        except BaseException:
            file.close()
            raise
        if poster:
            self._poster = key
        else:
            self._player = key
        return {"source": f"witty-media://video/{key}"}

    def close_player(self) -> None:
        """Invalidate the interactive URL before accepting a replacement."""

        self._retire(self._player)
        self._player = ""

    def close(self) -> None:
        """Release both admitted descriptors on shutdown."""

        self.close_player()
        self._retire(self._poster)
        self._poster = ""

    def _retire(self, key: str) -> None:
        with self._lock:
            lease = self._leases.pop(key, None)
            if lease is not None:
                if lease.deadline is not None:
                    lease.deadline.cancel()
                lease.file.close()

    async def call(self, method: str, params: dict[str, Any]) -> dict[str, Any] | None:
        """Serve only the main process; the preload does not expose these methods."""

        key = params.get("key")
        if not isinstance(key, str) or len(key) != 48:
            return None
        if method == "media.describe":
            with self._lock:
                lease = self._leases.get(key)
                return {"size": lease.size, "mime": lease.mime} if lease else None
        start, length = params.get("start"), params.get("length")
        if (
            method != "media.read"
            or type(start) is not int
            or type(length) is not int
            or not 0 <= start < 2**53
            or not 0 < length <= _CHUNK_BYTES
        ):
            return None
        return await asyncio.to_thread(self._read, key, start, length)

    def _read(self, key: str, start: int, length: int) -> dict[str, str] | None:
        with self._lock:
            lease = self._leases.get(key)
            if lease is None or start + length > lease.size:
                return None
            lease.file.seek(start)
            data = lease.file.read(length)
        return {"data": base64.b64encode(data).decode("ascii")} if len(data) == length else None
