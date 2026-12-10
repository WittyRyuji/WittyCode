# --------------------------------------------------------------------------
# Info      :   Open a regular local file without following component links, including Windows junctions.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-09
# Guide     :   Use the owning subsystem to bind this module to a project or turn.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Open a regular local file without following component links, including Windows junctions."""

from contextlib import ExitStack
import hashlib
import os
from pathlib import Path, PureWindowsPath
import re
import stat


def _allowed(path, protected):
    if protected and any(path.resolve().is_relative_to(p) for p in protected):
        raise PermissionError("Protected project location")


def _names(target, path, protected):
    _allowed(path, protected)
    with os.scandir(target) as entries:
        return sorted(e.name for e in entries if path / e.name not in protected)


def _open_windows(
    root: Path, parts: tuple[str, ...], listing=False, protected=(), check_only=False
):
    import ctypes as c
    import msvcrt
    from ctypes import wintypes as w

    kernel = c.WinDLL("kernel32", use_last_error=True)
    drive_type, create, attrs, close = (
        kernel.GetDriveTypeW,
        kernel.CreateFileW,
        kernel.GetFileInformationByHandleEx,
        kernel.CloseHandle,
    )
    drive_type.argtypes, drive_type.restype = [w.LPCWSTR], w.UINT
    create.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE]
    create.restype = w.HANDLE
    attrs.argtypes, attrs.restype = [w.HANDLE, c.c_int, w.LPVOID, w.DWORD], w.BOOL
    close.argtypes, close.restype = [w.HANDLE], w.BOOL
    # Including mapped drives: only removable, fixed, optical and RAM drives may be touched.
    if not re.fullmatch(r"[A-Za-z]:", root.drive) or drive_type(root.anchor) not in (2, 3, 5, 6):
        raise PermissionError("Not a plain local path")

    def open_one(path: Path, directory: bool) -> int:
        # OPEN_REPARSE_POINT opens each object itself, not its target (including junctions/cloud placeholders).
        # Share read only while descending, so an ancestor cannot be swapped or retagged before the final open.
        access, flags = (0x81, 0x02200000) if directory else (0x80000000, 0x00200000)
        handle = create(str(path), access, 1, None, 3, flags, None)
        if handle == c.c_void_p(-1).value:
            raise c.WinError(c.get_last_error())
        info = (w.DWORD * 2)()  # FILE_ATTRIBUTE_TAG_INFO
        if not attrs(handle, 9, c.byref(info), c.sizeof(info)):
            error = c.WinError(c.get_last_error())
            close(handle)
            raise error
        if (
            info[0] & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or bool(info[0] & stat.FILE_ATTRIBUTE_DIRECTORY) != directory
        ):
            close(handle)
            raise PermissionError("Not a plain local path")
        return handle

    path = Path(root.anchor)
    with ExitStack() as ancestors:
        for part in (*root.parts[1:], *(parts if listing else parts[:-1])):
            path /= part
            ancestors.callback(close, open_one(path, True))
        if listing:
            _allowed(path, protected)
            return [] if check_only else _names(path, path, protected)
        handle = open_one(path / parts[-1], False)
        try:
            return msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
        except BaseException:
            close(handle)
            raise


def _open_posix(root: Path, parts: tuple[str, ...], listing=False, protected=(), check_only=False):
    # The desktop target is Windows; keep descriptor-relative traversal for non-Windows core/test users too.
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    directory = os.open(root.anchor, flags | os.O_DIRECTORY)
    try:
        for part in (*root.parts[1:], *(parts if listing else parts[:-1])):
            child = os.open(part, flags | os.O_DIRECTORY, dir_fd=directory)
            os.close(directory)
            directory = child
        if listing:
            _allowed(root.joinpath(*parts), protected)
            return [] if check_only else _names(directory, root.joinpath(*parts), protected)
        return os.open(parts[-1], flags, dir_fd=directory)
    finally:
        os.close(directory)


def _validate(root, parts):
    if (
        not root.is_absolute()
        or ".." in root.parts
        or str(root).startswith(("//", "\\\\"))
        or any(
            not part
            or part != part.strip()
            or part.endswith(".")
            or any(c in '<>:"|?*/\\' or ord(c) < 32 for c in part)
            or PureWindowsPath(part).is_reserved()
            for part in parts
        )
    ):
        raise PermissionError("Not a local file path")


def list_local(root: Path, parts: tuple[str, ...], *, protected=(), check_only=False) -> list[str]:
    _validate(root, parts)
    return (_open_windows if os.name == "nt" else _open_posix)(
        root, parts, listing=True, protected=protected, check_only=check_only
    )


def open_local(root: Path, parts: tuple[str, ...], *, protected=()) -> int:
    """Return an owned read descriptor. Components must be literal names, never devices or ADS."""
    _validate(root, parts)
    if not parts:
        raise PermissionError("Missing file name")
    fd = (_open_windows if os.name == "nt" else _open_posix)(root, parts)
    try:
        _allowed(root.joinpath(*parts), protected)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise PermissionError("Not a regular local file")
        return fd
    except BaseException:
        os.close(fd)
        raise


def fingerprint(project, path):
    """Hash a regular local file through the same reader used by project tools."""
    if not project:
        return None
    try:
        with os.fdopen(open_local(Path(project), tuple(path.split("/"))), "rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()
    except (OSError, RuntimeError, ValueError):
        return None
