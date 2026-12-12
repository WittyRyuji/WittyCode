# --------------------------------------------------------------------------
# Info      :   Define the host operations used by desktop command handlers.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Implemented by Electron and substituted by isolated component tests.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol

from core.prompt.attachment import Attachment, Thumbnail
from desktop.ui.media.files import InlineVideoSource


class AppError(Exception):
    """A failure the user should read: the message is one Chinese sentence."""


async def open_external(open_url: Callable[[str], None], params: dict[str, Any]) -> None:
    url = params.get("url")
    if isinstance(url, str) and url.startswith(("http://", "https://", "mailto:")):
        open_url(url)


class Platform(Protocol):
    """What only the window system can do."""

    async def pick_folder(self, start: str) -> str | None: ...

    async def pick_files(self, start: str) -> list[str]: ...

    async def pick_sound(self, start: str) -> str | None: ...

    def play_sound(self, path: str) -> None: ...

    def stop_sound(self) -> None: ...

    def open_url(self, url: str) -> None: ...

    def reveal(self, path: str) -> None: ...

    def open_path(self, path: str) -> None:
        """Open a file or folder with the program the system has for it."""
        ...

    def open_with(self, path: str) -> None:
        """The system's own "open with" choice for a file."""
        ...

    def show_in_folder(self, path: str) -> None:
        """Show a file selected in its folder."""
        ...

    def thumbnail(self, attachment: Attachment) -> Thumbnail | None: ...

    def full_picture(self, attachment: Attachment) -> str | None:
        """A ``data:`` URI of the whole picture, for the big view."""
        ...

    async def video_poster(self, path: InlineVideoSource, width: int) -> dict[str, Any]: ...

    async def video_open(
        self, path: str, width: int, publish: Callable[[dict[str, Any]], None]
    ) -> dict[str, Any]: ...

    def video_control(self, action: str, params: dict[str, Any]) -> None: ...

    def video_close(self) -> None: ...

    def converted_picture(self, path: str) -> str:
        """A converted picture as a PNG data URI, decoded off the event loop."""
        ...

    def pdf_pages(self, path: str) -> list[tuple[float, float]]:
        """The size in points of every page of a PDF, for the side panel. Raises ``files.FileProblem`` for one that cannot be drawn."""
        ...

    def pdf_page(self, path: str, page: int, width: int) -> str:
        """Page ``page`` (from 0) of a PDF drawn ``width`` pixels wide, as a ``data:`` URI. Raises ``files.FileProblem``."""
        ...
