# --------------------------------------------------------------------------
# Info      :   Adapt existing platform actions to the Electron host.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Native actions are sent only on the private service pipe.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Platform implementation for the Electron stage, without a Qt event loop."""

from __future__ import annotations

import base64
from collections.abc import Callable
from typing import Any, Never

from desktop.core.app_core import AppError
from desktop.core.attachments import Attachment, Rejection, Thumbnail
from desktop.core.files import InlineVideoSource
from desktop.ui.service import Service


class ElectronPlatform:
    """Preserve AppCore's platform contract and reuse existing headless file decoders."""

    def __init__(self, service: Service) -> None:
        """Bind platform actions to this connection and load file decoders on demand."""

        self._wire = service
        self._pdf: Any = None

    async def pick_folder(self, start: str) -> str | None:
        """Ask the native host for a project folder."""

        result = await self._wire.ask_host("dialog.folder", {"start": start})
        return result[0] if result else None

    async def pick_files(self, start: str) -> list[str]:
        """Return only files selected in the native attachment dialog."""

        return await self._wire.ask_host("dialog.files", {"start": start})

    async def pick_sound(self, start: str) -> str | None:
        """Select a candidate notification sound for the core to validate."""

        result = await self._wire.ask_host("dialog.sound", {"start": start})
        return result[0] if result else None

    def play_sound(self, path: str) -> None:
        """Play the core's validated notification sound."""

        self._wire.notify_host("audio.play", {"path": path})

    def stop_sound(self) -> None:
        """Stop playback and invalidate pending loads of an earlier sound."""

        self._wire.notify_host("audio.stop", {})

    def reveal(self, path: str) -> None:
        """Show the project folder in the system file browser."""

        self.open_path(path)

    def open_path(self, path: str) -> None:
        """Open a path already resolved by the core using its default association."""

        self._wire.notify_host("shell.openPath", {"path": path})

    def show_in_folder(self, path: str) -> None:
        """Select a file without launching it."""

        self._wire.notify_host("shell.reveal", {"path": path})

    def open_url(self, url: str) -> None:
        """Ask the native host to open an approved URL scheme externally."""

        self._wire.notify_host("shell.openExternal", {"url": url})

    def open_with(self, path: str) -> None:
        """Open the system's association chooser for a resolved path."""

        self._wire.notify_host("shell.openWith", {"path": path})

    def window_is_maximized(self) -> bool:
        """Seed the initial view; later window state comes directly from Electron."""

        return False

    def window_minimize(self) -> Never:
        """Refuse Python writes to Electron's window state."""

        raise AppError("此窗口操作应由桌面宿主处理。")

    window_toggle_maximize = window_minimize
    window_close = window_minimize
    window_start_move = window_minimize

    def window_start_resize(self, edge: str) -> None:
        """Refuse manual resizing because Electron already owns native borders."""

        self.window_minimize()

    def load_path(self, path: str) -> Attachment | Rejection:
        """Read a picked file through the existing attachment admission rules."""

        from desktop.ui.attachments import load_path

        return load_path(path)

    def load_bytes(self, name: str, data: bytes) -> Attachment | Rejection:
        """Apply the same admission rules to renderer-supplied bytes."""

        from desktop.ui.attachments import load_bytes

        return load_bytes(name, data)

    def thumbnail(self, attachment: Attachment) -> Thumbnail | None:
        """Make a bounded thumbnail for an admitted image."""

        from desktop.ui.imaging import thumbnail

        return thumbnail(attachment.data) if attachment.kind == "image" and attachment.data else None

    def full_picture(self, attachment: Attachment) -> str | None:
        """Return image bytes, never a renderer-visible filesystem URL."""

        if attachment.kind != "image" or not attachment.data:
            return None
        media = attachment.media_type or "image/png"
        return f"data:{media};base64,{base64.b64encode(attachment.data).decode('ascii')}"

    def converted_picture(self, path: str) -> str:
        """Decode an image format Chromium cannot display directly."""

        from desktop.ui.imageview import picture_png

        return picture_png(path)

    def _pdf_reader(self) -> Any:
        """Reuse one reader for an open PDF instead of retaining every file."""

        if self._pdf is None:
            from desktop.ui.pdfview import PdfReader

            self._pdf = PdfReader()
        return self._pdf

    def pdf_pages(self, path: str) -> list[tuple[float, float]]:
        """Get the page geometry without transferring the PDF to the renderer."""

        return self._pdf_reader().pages(path)

    def pdf_page(self, path: str, page: int, width: int) -> str:
        """Convert a single visible page to a bounded raster image."""

        return self._pdf_reader().page_image(path, page, width)

    async def video_poster(self, path: InlineVideoSource, width: int) -> dict[str, Any]:
        """Fail explicitly while the Electron video backend is not wired."""

        raise AppError("当前 Electron 候选尚不支持视频预览。")

    async def video_open(
        self, path: str, width: int, publish: Callable[[dict[str, Any]], None]
    ) -> dict[str, Any]:
        """Do not silently fall back to a Qt video window."""

        raise AppError("当前 Electron 候选尚不支持视频预览。")

    def video_control(self, action: str, params: dict[str, Any]) -> None:
        """Report that there is no interactive player in this host yet."""

        raise AppError("当前没有视频预览。")

    def video_close(self) -> None:
        """Honor the core's unconditional cleanup with no player allocated."""

    def close(self) -> None:
        """Release any lazily loaded document resources after core shutdown."""

        if self._pdf is not None:
            self._pdf.close()
            self._pdf = None
