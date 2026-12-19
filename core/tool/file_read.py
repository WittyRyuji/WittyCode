# --------------------------------------------------------------------------
# Info      :   Page text and pictures and list directory entries for local model tools.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Page text and pictures and list directory entries for local model tools."""

from __future__ import annotations

import base64
import hashlib
import os
import stat
from pathlib import Path
from typing import Any

from core.tool.file_access import (
    _fold,
    _human_size,
    _io_error,
    _not_found,
    _resolve_quietly,
    _target,
    is_protected,
)
from core.tool.file_text import (
    BINARY_PROBE,
    MAX_READ_BYTES,
    _cut,
    _decode,
    _is_binary,
    _split_lines,
)
from core.tool.image_files import MEDIA_TYPES, picture_info
from core.tool.paths import unquoted
from core.tool.registry import (
    ToolContext,
    ToolError,
    ToolResult,
)

DEFAULT_READ_LIMIT = 2000
MAX_LINE_CHARS = 2000
MAX_READ_CHARS = 48_000
"""A page stays below the loop's output cap, with room for the pagination footer and reminders."""
MAX_LIST_ENTRIES = 500


def _format_numbered(lines: list[str], first: int) -> tuple[list[str], int]:
    out: list[str] = []
    used = 0
    for number, line in enumerate(lines, start=first):
        text = f"{number:>6}\t{_cut(line, MAX_LINE_CHARS)}"
        if out and used + len(text) > MAX_READ_CHARS:
            break
        out.append(text)
        used += len(text) + 1
    return out, first + len(out) - 1


def _read_window(
    path: Path, offset: int, limit: int, ctx: ToolContext, encoding: str = "utf-8"
) -> tuple[list[str], int | None, bool]:
    """Lines ``offset``..``offset+limit-1`` of a file too big to load; the total is unknown."""
    lines: list[str] = []
    more = False
    with path.open("rb") as handle:
        if b"\0" in handle.read(BINARY_PROBE):
            raise ToolError(
                "tool.format",
                f"{path} looks like a binary file (it contains NUL bytes); it cannot be read as text.",
            )
        handle.seek(0)
        for number, raw in enumerate(handle, start=1):
            if number % 50_000 == 0 and ctx.abort.is_set():
                raise ToolError("tool.cancelled", "Stopped by the user.")
            if number < offset:
                continue
            if len(lines) >= limit:
                more = True
                break
            text = raw.decode(encoding, "replace").rstrip("\r\n")
            lines.append(text.removeprefix("\ufeff") if number == 1 else text)
    return lines, None, more


def _read_picture(path: Path, media_type: str, size: int, ctx: ToolContext) -> ToolResult:
    if not ctx.supports_images:
        raise ToolError(
            "tool.format", f"{path} is a picture, but the current model does not support images."
        )
    too_large = f"{path} is over the {_human_size(MAX_READ_BYTES)} picture limit; resize or compress it before reading."
    if size > MAX_READ_BYTES:
        raise ToolError("tool.too_large", too_large)
    with path.open("rb") as handle:
        data = handle.read(MAX_READ_BYTES + 1)
    size = len(data)
    if size > MAX_READ_BYTES:
        raise ToolError("tool.too_large", too_large)
    try:
        width, height, animated = picture_info(path, media_type, data)
    except ValueError as error:
        raise ToolError("tool.format", str(error)) from None
    note = " Most models only see the first frame of an animated GIF." if animated else ""
    return ToolResult(
        f"{path} ({media_type}, {width} x {height} px, {_human_size(size)}).{note}",
        images=[{"media_type": media_type, "data": base64.b64encode(data).decode("ascii")}],
    )


def read_file(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    path = _target(ctx, args["file_path"])
    narrowed = "offset" in args or "limit" in args
    offset = args.get("offset", 1)
    limit = args.get("limit", DEFAULT_READ_LIMIT)
    try:
        info = path.stat()
    except FileNotFoundError:
        raise ToolError("tool.not_found", _not_found("File", path)) from None
    except OSError as error:
        raise _io_error("access", path, error) from None
    if stat.S_ISDIR(info.st_mode):
        raise ToolError(
            "tool.arguments", f"{path} is a folder, not a file. Use list_dir to see its contents."
        )
    if not stat.S_ISREG(info.st_mode):
        raise ToolError("tool.format", f"{path} is not a regular file.")
    media_type = MEDIA_TYPES.get(Path(unquoted(args["file_path"])).suffix.lower())
    if media_type:
        try:
            return _read_picture(path, media_type, info.st_size, ctx)
        except OSError as error:
            raise _io_error("read", path, error) from None
    if info.st_size > MAX_READ_BYTES and not narrowed:
        raise ToolError(
            "tool.too_large",
            f"{path} is {_human_size(info.st_size)}, over the {_human_size(MAX_READ_BYTES)} limit for reading a whole file. "
            "Pass offset and limit to read a part of it, or use grep to find what you need.",
        )
    note = ""
    encoding = args.get("encoding") or ctx.read_encodings.get(_fold(str(path)))
    try:
        if info.st_size > MAX_READ_BYTES:
            lines, total, more = _read_window(path, offset, limit, ctx, encoding or "utf-8")
            window = lines
        else:
            data = path.read_bytes()
            if _is_binary(data):
                raise ToolError(
                    "tool.format",
                    f"{path} looks like a binary file (it contains NUL bytes); it cannot be read as text.",
                )
            decoded = _decode(data, encoding)
            if decoded.lossy:
                note = (
                    "[Note: the file is not valid UTF-8; undecodable bytes are shown as U+FFFD.]\n"
                )
            elif decoded.ambiguous:
                note = "[Note: GB18030 is only a guess; other legacy encodings can decode to different text. Re-read with the correct encoding (gb18030, big5, shift_jis or cp1252) before editing.]\n"
            all_lines = _split_lines(decoded.text)
            total = len(all_lines)
            window = all_lines[offset - 1 : offset - 1 + limit]
            more = offset - 1 + limit < total
    except OSError as error:
        raise _io_error("read", path, error) from None
    if info.st_size <= MAX_READ_BYTES and (total == 0 or window):
        ctx.read_files[_fold(str(path))] = hashlib.sha256(data).hexdigest()
        if encoding:
            ctx.read_encodings[_fold(str(path))] = encoding
    if total == 0:
        return ToolResult(f"{note}(The file is empty.)")
    if not window:
        size = f", which has {total} lines" if total is not None else ""
        raise ToolError("tool.arguments", f"offset {offset} is past the end of the file{size}.")
    numbered, last = _format_numbered(window, offset)
    cut_by_size = last < offset + len(window) - 1
    body = "\n".join(numbered)
    if more or cut_by_size:
        of = f" of {total}" if total is not None else ""
        extra = "" if total is not None else " The file has more lines."
        body += f"\n[Showing lines {offset}-{last}{of}.{extra} Call read_file again with offset={last + 1} to continue.]"
    return ToolResult(note + body)


# --------------------------------------------------------------------------- list_dir


def list_dir(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    path = _target(ctx, args["directory_path"])
    if not path.exists():
        raise ToolError("tool.not_found", _not_found("Folder", path))
    if not path.is_dir():
        raise ToolError(
            "tool.arguments", f"{path} is a file, not a folder. Use read_file to read it."
        )
    entries: list[tuple[bool, str, int | None]] = []
    try:
        with os.scandir(path) as scan:
            for entry in scan:
                if ctx.protected and is_protected(ctx, _resolve_quietly(path / entry.name)):
                    continue
                try:
                    is_dir = entry.is_dir()
                    size = None if is_dir else entry.stat().st_size
                except OSError:
                    is_dir, size = False, None
                entries.append((is_dir, entry.name, size))
    except OSError as error:
        raise _io_error("list", path, error) from None
    entries.sort(key=lambda item: (not item[0], item[1].lower(), item[1]))
    lines = [f"{path} ({len(entries)} {'entry' if len(entries) == 1 else 'entries'})"]
    for is_dir, name, size in entries[:MAX_LIST_ENTRIES]:
        if is_dir:
            lines.append(f"{name}/")
        else:
            lines.append(f"{name} ({_human_size(size)})" if size is not None else name)
    if len(entries) > MAX_LIST_ENTRIES:
        lines.append(
            f"[Showing the first {MAX_LIST_ENTRIES} of {len(entries)} entries. Use glob to narrow the search.]"
        )
    elif not entries:
        lines.append("(empty folder)")
    return ToolResult("\n".join(lines))
