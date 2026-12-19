# --------------------------------------------------------------------------
# Info      :   Serve desktop file previews without depending on a session controller.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   The page supplies a conversation id, never the root for an automatic read.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from desktop.localization.messages import message
from desktop.ui.media import files as filetools
from desktop.ui.service.errors import AppError
from desktop.ui.service.platform import Platform


@dataclass(frozen=True)
class PreviewScope:
    project: str
    is_open: Callable[[], bool]


class FilePanel:
    """Own preview concurrency and the one interactive video lease for a desktop window."""

    def __init__(
        self,
        platform: Platform,
        scope: Callable[[str], PreviewScope],
        emit: Callable[[str, dict[str, Any]], None],
    ) -> None:
        self.platform = platform
        self._scope = scope
        self.emit = emit
        self.lease: tuple[str, str] | None = None
        self._inline_video_posters = asyncio.Lock()
        self._inline_images = asyncio.Semaphore(2)
        self.commands = {
            "files.resolve": self.resolve,
            "files.read": self.read,
            "files.page": self.page,
            "files.inlineImage": self.inline_image,
            "files.inlineVideoPoster": self.inline_video_poster,
            "files.video": self.video,
            "files.open": self.open,
        }

    def close_session(self, cid: str) -> None:
        if self.lease is not None and self.lease[0] == cid:
            self.close()

    async def _file_named(self, params: dict[str, Any]) -> tuple[Path, filetools.Ref]:
        scope = self._scope(params["id"])
        raw = params.get("path")
        if not isinstance(raw, str) or not raw.strip():
            raise AppError("media.file.required")
        return await asyncio.to_thread(filetools.resolve, raw, scope.project)

    async def resolve(self, params: dict[str, Any]) -> dict[str, Any]:
        """Where a path the way the model wrote it is, for the page's menu (copy the path)."""
        path, ref = await self._file_named(params)
        return {"path": str(path), "isDir": path.is_dir(), "line": ref.line}

    async def read(self, params: dict[str, Any]) -> dict[str, Any]:
        """Text or preview metadata; this read does not own the video player."""
        path, ref = await self._file_named(params)
        kind = await asyncio.to_thread(filetools.preview_kind, path)
        if kind is not None and not (kind == "html" and ref.line is not None):
            size = await asyncio.to_thread(filetools.preview_size, path, kind)
            pages = (
                [{"w": w, "h": h} for w, h in self.platform.pdf_pages(str(path))]
                if kind == "pdf"
                else []
            )
            return {
                "kind": kind,
                "path": str(path),
                "name": path.name,
                "dir": str(path.parent),
                "text": "",
                "size": size,
                "lines": 0,
                "encoding": "",
                "truncated": False,
                "markdown": False,
                "line": None,
                "lineEnd": None,
                "pages": pages,
            }
        panel = await asyncio.to_thread(filetools.read_for_panel, path)
        text, cut_lines = panel.text, False
        if panel.lines > filetools.PANEL_LINES:
            text, cut_lines = "\n".join(panel.text.split("\n")[: filetools.PANEL_LINES]), True
        return {
            "kind": "text",
            "pages": [],
            "path": str(path),
            "name": path.name,
            "dir": str(path.parent),
            "text": text,
            "size": panel.size,
            "lines": panel.lines,
            "encoding": panel.encoding,
            "truncated": panel.truncated or cut_lines,
            "markdown": panel.markdown,
            "line": ref.line,
            "lineEnd": ref.end,
        }

    async def page(self, params: dict[str, Any]) -> dict[str, Any]:
        """A PDF page at the requested width, or the bytes of a picture or Office file (``data:`` URIs)."""
        path, _ = await self._file_named(params)
        kind = await asyncio.to_thread(filetools.preview_kind, path)
        page, width = params.get("page", 0), params.get("width", 900)
        if kind is None or kind in ("video", "html"):
            raise AppError("media.file.render")
        if (
            not (
                isinstance(page, int)
                and not isinstance(page, bool)
                and isinstance(width, int)
                and not isinstance(width, bool)
            )
            or page < 0
        ):
            raise AppError("media.pdf.arguments")
        if kind == "pdf":
            url = self.platform.pdf_page(str(path), page, width)
        elif kind == "image":
            if path.suffix.lower() in filetools.CONVERTED_IMAGES:
                url = await asyncio.to_thread(self.platform.converted_picture, str(path))
            else:
                url = await asyncio.to_thread(filetools.image_data_url, path)
        elif page == 0:
            url = await asyncio.to_thread(filetools.office_data_url, path, kind)
        else:
            raise AppError("media.pdf.page")
        return {"url": url}

    async def inline_image(self, params: dict[str, Any]) -> dict[str, Any]:
        """Automatic reads always use the message's own project and the restricted media reader."""

        from desktop.ui.media.pictures import gif_poster_png

        cid = params.get("id")
        if not isinstance(cid, str):
            raise AppError("media.session.required")
        scope = self._scope(cid)
        async with self._inline_images:
            if not scope.is_open():
                raise AppError("session.closed")
            image = await asyncio.to_thread(
                filetools.inline_image,
                params.get("path"),
                scope.project,
                gif_poster=gif_poster_png,
            )
        if not scope.is_open():
            raise AppError("session.closed")
        return image

    async def inline_video_poster(self, params: dict[str, Any]) -> dict[str, Any]:
        """One short-lived, silent decode at a time, wholly separate from the playback lease."""
        cid, width = params.get("id"), params.get("width")
        if not isinstance(cid, str):
            raise AppError("media.session.required")
        if type(width) is not int or width <= 0:
            raise AppError("media.video.width")
        scope = self._scope(cid)

        def check_session() -> None:
            if not scope.is_open():
                raise AppError("session.closed")

        async with self._inline_video_posters:
            check_session()
            source = await self._open_inline_video(params.get("path"), scope.project)
            with source.file:
                check_session()
                info = await self.platform.video_poster(source, min(width, 1280))
                check_session()
                return info

    def close(self, *, replaced: bool = False) -> None:
        lease, self.lease = self.lease, None
        if lease is not None:
            self.platform.video_close()
            if replaced:
                self.emit("files.video", {"token": lease[1], "released": True})

    async def _open_inline_video(self, raw: Any, project: str) -> filetools.InlineVideoSource:
        opening = asyncio.create_task(asyncio.to_thread(filetools.open_inline_video, raw, project))
        try:
            return await asyncio.shield(opening)
        except asyncio.CancelledError:
            # A thread already opening a file cannot be cancelled; reclaim its result if the bridge goes away.
            def dispose(task: asyncio.Task[filetools.InlineVideoSource]) -> None:
                if not task.cancelled() and task.exception() is None:
                    task.result().file.close()

            opening.add_done_callback(dispose)
            raise

    async def video(self, params: dict[str, Any]) -> dict[str, Any] | None:
        """Only the owning session and mount token may change or close a live video."""
        cid, token, action = params.get("id"), params.get("token"), params.get("action")
        if not isinstance(cid, str) or not isinstance(token, str) or not 1 <= len(token) <= 64:
            raise AppError("media.video.required")
        lease = (cid, token)
        if action == "open":
            scope = self._scope(cid)
            width = params.get("width")
            if type(width) is not int or width <= 0:
                raise AppError("media.video.width")
            inline = params.get("inline", False)
            if type(inline) is not bool:
                raise AppError("media.video.type")
            if not scope.is_open():
                raise AppError("media.video.closed")
            self.close(replaced=True)
            self.lease = lease

            def publish(payload: dict[str, Any]) -> None:
                if self.lease is lease:
                    self.emit("files.video", {**payload, "token": token})

            source: filetools.InlineVideoSource | None = None
            try:
                name: str
                if inline:
                    source = await self._open_inline_video(params.get("path"), scope.project)
                    name = source
                else:
                    path, _ = await self._file_named(params)
                    if await asyncio.to_thread(filetools.preview_kind, path) != "video":
                        raise AppError("media.video.preview")
                    name = str(path)
                if self.lease is not lease:
                    raise AppError("media.video.closed")
                info = await self.platform.video_open(name, min(width, 1280), publish)
                if self.lease is not lease:
                    raise AppError("media.video.closed")
                return info
            except BaseException:
                if self.lease is lease:
                    self.close()
                raise
            finally:
                if source is not None:
                    source.file.close()
        if action not in ("play", "pause", "seek", "volume", "close"):
            raise AppError("media.video.action")
        if self.lease != lease:
            return (
                None  # An old panel's cleanup or delayed control must not affect its replacement.
            )
        if action == "close":
            self.close()
            return None
        if action == "seek" and (
            type(params.get("position")) is not int or not 0 <= params["position"] < 2**53
        ):
            raise AppError("media.video.position")
        if action == "volume":
            volume = params.get("volume")
            if (
                type(volume) not in (int, float)
                or not 0 <= volume <= 1
                or type(params.get("muted")) is not bool
            ):
                raise AppError("media.video.volume")
        self.platform.video_control(action, params)
        return None

    async def open(self, params: dict[str, Any]) -> dict[str, Any]:
        """Open a file outside the window: with the default program, by the system's "open with" choice, or selected in its
        folder. A program or a script is never run by a click: the default way shows it in its folder instead."""
        how = params.get("how")
        if how not in ("default", "choose", "reveal"):
            raise AppError("media.file.action")
        path, _ = await self._file_named(params)
        target = str(path)
        if how == "reveal":
            self.platform.show_in_folder(target)
        elif how == "choose":
            self.platform.open_with(target)
        elif path.is_dir():
            self.platform.open_path(target)
        elif filetools.is_runnable(path):
            self.platform.show_in_folder(target)
            return {
                "ok": True,
                "shown": True,
                "message": message("media.file.revealed", name=path.name),
            }
        else:
            self.platform.open_path(target)
        return {"ok": True}
