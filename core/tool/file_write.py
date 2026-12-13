# --------------------------------------------------------------------------
# Info      :   Serialize guarded edits and issue a receipt only when a write commits.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Serialize guarded edits and issue a receipt only when a write commits."""

from __future__ import annotations

import contextlib
import difflib
import hashlib
import os
import secrets
import stat
import threading
import time
import weakref
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.tool.diffs import FileDiff, diff_for_new_file, diff_from_contents
from core.tool.file_access import _fold, _human_size, _io_error, _not_found, _target
from core.tool.file_text import MAX_READ_BYTES, _cut_text, _decode, _is_binary, _split_lines
from core.tool.registry import (
    STOPPED_NOTHING_WRITTEN,
    ToolContext,
    ToolError,
    ToolResult,
    ToolSpec,
    validate_arguments,
)

REPLACE_ATTEMPTS = 3
REPLACE_RETRY_SECONDS = 0.05


class _Writer:
    __slots__ = ("lock", "__weakref__")

    def __init__(self) -> None:
        self.lock = threading.Lock()


_writers: weakref.WeakValueDictionary[str, _Writer] = weakref.WeakValueDictionary()
_writers_guard = threading.Lock()


@contextlib.contextmanager
def _one_writer(path: Path) -> Iterator[None]:
    """One create or edit of ``path`` at a time, from reading it to writing it: two calls on one file must not both read
    the old text and then each write their own version of it."""
    key = _fold(str(path))
    with _writers_guard:
        writer = _writers.get(key)
        if writer is None:
            writer = _writers[key] = _Writer()
    with writer.lock:
        yield


def _refuse_if_stopped(ctx: ToolContext) -> None:
    if ctx.abort.is_set():
        raise ToolError("tool.cancelled", STOPPED_NOTHING_WRITTEN)


def _write(path: Path, data: bytes, ctx: ToolContext) -> None:
    """Replace ``path`` with ``data`` as a whole, or write it in place when it cannot be replaced.

    Every write goes through ``ctx.writes``, which makes "is this call stopped?" and "commit this write" one decision:
    a stopped call leaves the file alone, including between two attempts at replacing it, and a call whose commit has
    begun is reported as unknown instead of stopped. A replaced file keeps its permission bits.
    """
    _refuse_if_stopped(ctx)
    try:
        mode: int | None = stat.S_IMODE(path.stat().st_mode)
    except OSError:
        mode = None
    temporary = _temporary_beside(path, data)
    if temporary is not None:
        replaced = False
        try:
            replaced = _replace(temporary, path, ctx)
        finally:
            if not replaced:
                with contextlib.suppress(OSError):
                    os.unlink(temporary)
        if replaced:
            if mode is not None:
                with contextlib.suppress(OSError):
                    os.chmod(path, mode)
            return
    with ctx.writes.commit(ctx.abort) as written:
        path.write_bytes(data)
        written()


def _temporary_beside(path: Path, data: bytes) -> Path | None:
    """A new file holding ``data`` in the folder of ``path`` (so that replacing is a rename on one volume), or None when
    none can be created there. Opened like an ordinary new file, so a new file gets the usual permissions."""
    temporary = path.with_name(f".{path.name[:100]}.{secrets.token_hex(4)}.tmp")
    try:
        descriptor = os.open(
            temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o666
        )
    except OSError:
        return None
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise
    return temporary


def _replace(temporary: Path, path: Path, ctx: ToolContext) -> bool:
    """``os.replace``, tried a few times: a virus scanner or an indexer may hold the file for a moment. False when the
    file stays locked against it.

    Each attempt is a commit of its own, so a stop that arrives while the file is locked (or during the wait between
    two attempts) still leaves it alone.
    """
    for attempt in range(REPLACE_ATTEMPTS):
        with ctx.writes.commit(ctx.abort) as written:
            try:
                os.replace(temporary, path)
            except PermissionError:
                pass
            else:
                written()
                return True
        if attempt + 1 < REPLACE_ATTEMPTS:
            time.sleep(REPLACE_RETRY_SECONDS)
    return False


# --------------------------------------------------------------------------- create_file / edit_file


def create_file(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    path = _target(ctx, args["file_path"])
    content: str = args["content"]
    if path.is_dir():
        raise ToolError("tool.arguments", f"{path} is a folder, not a file.")
    try:
        data = content.encode("utf-8")
    except UnicodeEncodeError:
        raise ToolError(
            "tool.format",
            "content has characters that cannot be written as UTF-8 (a lone surrogate).",
        ) from None
    with _one_writer(path):
        existed = path.exists()
        try:
            before = None
            if existed:
                if path.stat().st_size > MAX_READ_BYTES:
                    raise ToolError(
                        "tool.too_large",
                        "The existing file is too large to replace safely; read and edit a smaller part instead.",
                    )
                original = path.read_bytes()
                if ctx.read_files.get(_fold(str(path))) != hashlib.sha256(original).hexdigest():
                    raise ToolError(
                        "tool.conflict",
                        "The existing file has not been read in this conversation or has changed since it was read. Use read_file first, then retry with the current content.",
                    )
                decoded = _decode(original, ctx.read_encodings.get(_fold(str(path))))
                if _is_binary(original) or decoded.lossy or decoded.ambiguous:
                    raise ToolError(
                        "tool.format",
                        "The existing file cannot be decoded safely; re-read with an explicit encoding before replacing it.",
                    )
                before = decoded.text
                normal = content.replace("\r\n", "\n")
                crlf = before.count("\r\n") > before.count("\n") - before.count("\r\n")
                data = decoded.bom + (normal.replace("\n", "\r\n") if crlf else normal).encode(
                    decoded.codec
                )
            _refuse_if_stopped(ctx)
            path.parent.mkdir(parents=True, exist_ok=True)
            _write(path, data, ctx)
            written = ctx.read_files[_fold(str(path))] = hashlib.sha256(data).hexdigest()
        except OSError as error:
            raise _io_error("write", path, error) from None
    diff = (
        diff_from_contents(str(path), before, content)
        if existed
        else diff_for_new_file(str(path), content)
    )
    verb = "Overwrote" if existed else "Created"
    return ToolResult(
        f"{verb} {path} ({len(_split_lines(content))} lines, {_human_size(len(data))}).",
        diffs=(diff,),
        write_receipt=(
            str(path),
            hashlib.sha256(original).hexdigest() if existed else "absent",
            written,
        ),
    )


def _existing_text(path: Path) -> str:
    if path.stat().st_size > MAX_READ_BYTES:
        return ""
    return _decode(path.read_bytes()).text


@dataclass(frozen=True)
class _EditPlan:
    path: Path
    before: str
    after: str
    count: int
    codec: str
    bom: bytes
    crlf: bool
    mixed: bool
    original_digest: str


def _line_of(text: str, index: int) -> int:
    return text.count("\n", 0, index) + 1


def _mismatch_hint(text: str, old: str) -> str:
    file_lines = text.split("\n")
    old_lines = old.split("\n")
    stripped = [line.strip() for line in file_lines]
    wanted = [line.strip() for line in old_lines]
    first = next((index for index, line in enumerate(wanted) if line), None)
    if first is None:
        return "old_str contains only whitespace."
    best: tuple[int, int] | None = None
    for position, line in enumerate(stripped):
        if line != wanted[first] or position < first:
            continue
        start = position - first
        run = 0
        while (
            run < len(wanted)
            and start + run < len(stripped)
            and stripped[start + run] == wanted[run]
        ):
            run += 1
        if best is None or run > best[0]:
            best = (run, start)
    if best:
        run, start = best
        if run == len(wanted):
            return (
                f"The text matches lines {start + 1}-{start + run} only when leading/trailing whitespace is ignored, "
                "so the indentation or spacing differs. Copy the exact text from read_file."
            )
        at = start + run
        actual = file_lines[at] if at < len(file_lines) else "<end of file>"
        return (
            f"The first lines of old_str match at line {start + 1}, but line {run + 1} of old_str differs from line {at + 1} of the file.\n"
            f"  old_str: {_cut_text(old_lines[run])}\n  file:    {_cut_text(actual)}"
        )
    pool = [line for line in dict.fromkeys(stripped[:20_000]) if line]
    close = difflib.get_close_matches(wanted[first], pool, n=1, cutoff=0.6)
    if close:
        number = stripped.index(close[0]) + 1
        return f"The closest line in the file is line {number}: {_cut_text(file_lines[number - 1])}"
    return "No similar line was found; the file may have changed. Read it again with read_file."


def _plan_edit(ctx: ToolContext, args: dict[str, Any]) -> _EditPlan:
    path = _target(ctx, args["file_path"])
    old_str: str = args["old_str"].replace("\r\n", "\n")
    new_str: str = args["new_str"].replace("\r\n", "\n")
    change_all = bool(args.get("change_all", False))
    if old_str == new_str:
        raise ToolError(
            "tool.arguments", "old_str and new_str are identical; there is nothing to change."
        )
    if not old_str:
        raise ToolError(
            "tool.arguments",
            "old_str is empty. To add text, include the surrounding lines in old_str; to create a file, use create_file.",
        )
    try:
        info = path.stat()
    except FileNotFoundError:
        raise ToolError(
            "tool.not_found", _not_found("File", path) + " To create a new file use create_file."
        ) from None
    except OSError as error:
        raise _io_error("access", path, error) from None
    if stat.S_ISDIR(info.st_mode):
        raise ToolError("tool.arguments", f"{path} is a folder, not a file.")
    if info.st_size > MAX_READ_BYTES:
        raise ToolError(
            "tool.too_large",
            f"{path} is {_human_size(info.st_size)}; files over {_human_size(MAX_READ_BYTES)} cannot be edited.",
        )
    try:
        data = path.read_bytes()
    except OSError as error:
        raise _io_error("read", path, error) from None
    if _is_binary(data):
        raise ToolError(
            "tool.format",
            f"{path} looks like a binary file (it contains NUL bytes) and cannot be edited as text.",
        )
    decoded = _decode(data, ctx.read_encodings.get(_fold(str(path))))
    if decoded.lossy:
        raise ToolError(
            "tool.format",
            f"{path} is not valid UTF-8. Re-read it with the correct explicit encoding before editing; nothing was written.",
        )
    if decoded.ambiguous:
        raise ToolError(
            "tool.format",
            f"{path} has an ambiguous text encoding. Re-read it with the correct explicit encoding before editing; nothing was written.",
        )
    crlf_count = decoded.text.count("\r\n")
    lf_count = decoded.text.count("\n") - crlf_count
    text = decoded.text.replace("\r\n", "\n")
    count = text.count(old_str)
    if count == 0:
        raise ToolError(
            "tool.conflict", f"old_str was not found in {path}. {_mismatch_hint(text, old_str)}"
        )
    if count > 1 and not change_all:
        positions, cursor = [], 0
        for _ in range(min(count, 5)):
            cursor = text.index(old_str, cursor)
            positions.append(str(_line_of(text, cursor)))
            cursor += len(old_str)
        more = ", ..." if count > 5 else ""
        raise ToolError(
            "tool.conflict",
            f"old_str appears {count} times in {path} (lines {', '.join(positions)}{more}). "
            "Include more surrounding lines to make it unique, or set change_all to true to replace every occurrence.",
        )
    after = text.replace(old_str, new_str) if change_all else text.replace(old_str, new_str, 1)
    return _EditPlan(
        path,
        text,
        after,
        count if change_all else 1,
        decoded.codec,
        decoded.bom,
        crlf_count > lf_count,
        crlf_count > 0 and lf_count > 0,
        hashlib.sha256(data).hexdigest(),
    )


def edit_file(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    with _one_writer(_target(ctx, args["file_path"])):
        plan = _plan_edit(ctx, args)
        out = plan.after.replace("\n", "\r\n") if plan.crlf else plan.after
        try:
            data = plan.bom + out.encode(plan.codec)
        except UnicodeEncodeError:
            raise ToolError(
                "tool.format",
                "new_str has characters that cannot be written back in the file's encoding.",
            ) from None
        try:
            _write(plan.path, data, ctx)
            written = ctx.read_files[_fold(str(plan.path))] = hashlib.sha256(data).hexdigest()
        except OSError as error:
            raise _io_error("write", plan.path, error) from None
    diff = diff_from_contents(str(plan.path), plan.before, plan.after)
    note = (
        " The file mixed line endings; all lines now use " + ("CRLF." if plan.crlf else "LF.")
        if plan.mixed
        else ""
    )
    plural = "s" if plan.count != 1 else ""
    return ToolResult(
        f"Edited {plan.path}: replaced {plan.count} occurrence{plural} (+{diff.added} -{diff.removed} lines).{note}",
        diffs=(diff,),
        write_receipt=(str(plan.path), plan.original_digest, written),
    )


def preview_diff(ctx: ToolContext, spec: ToolSpec, args: Any) -> FileDiff | None:
    """The diff a create_file / edit_file call would make against the disk as it is now; None when it cannot apply."""
    try:
        clean = validate_arguments(spec.parameters, args)
        if spec.name == "edit_file":
            plan = _plan_edit(ctx, clean)
            return diff_from_contents(str(plan.path), plan.before, plan.after)
        if spec.name == "create_file":
            path = _target(ctx, clean["file_path"])
            if path.is_file():
                return diff_from_contents(str(path), _existing_text(path), clean["content"])
            return diff_for_new_file(str(path), clean["content"])
    except (ToolError, OSError):
        return None
    return None
