# --------------------------------------------------------------------------
# Info      :   Collect project-relative change notifications during a foreground command.
# Author    :   WittyCode contributors
# Date      :   2026-12-15
# Guide     :   Directory notifications have no writer identity. Never use them as write receipts.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import json
import os
import struct
from pathlib import Path

if os.name == "nt":
    import _winapi
    import ctypes
    from ctypes import wintypes

    class _Overlapped(ctypes.Structure):
        _fields_ = [
            ("internal", ctypes.c_size_t),
            ("high", ctypes.c_size_t),
            ("offset", ctypes.c_uint64),
            ("event", wintypes.HANDLE),
        ]

    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel.ReadDirectoryChangesW.argtypes = (
        wintypes.HANDLE,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.BOOL,
        wintypes.DWORD,
        wintypes.LPDWORD,
        ctypes.POINTER(_Overlapped),
        wintypes.LPVOID,
    )
    _kernel.CancelIoEx.argtypes = (wintypes.HANDLE, ctypes.POINTER(_Overlapped))
    _kernel.GetOverlappedResult.argtypes = (
        wintypes.HANDLE,
        ctypes.POINTER(_Overlapped),
        wintypes.LPDWORD,
        wintypes.BOOL,
    )


class DirectoryChanges:
    """One outstanding read. Windows queues changes on the directory handle between reads."""

    def __init__(self, root: Path, *, retained: list[str]):
        from core.session.record.output import MAX_OUTPUT_BYTES

        self.root = root
        self._retained = set(retained)
        used = len(json.dumps(retained, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        self._remaining = MAX_OUTPUT_BYTES - used
        self.names: set[str] = set()
        self.incomplete = False
        self._handle = None
        self._timer = None
        self._pending = False

    def __enter__(self):
        if os.name != "nt":
            self.incomplete = True
            return self
        # FILE_LIST_DIRECTORY, share read/write/delete, OPEN_EXISTING, OVERLAPPED | BACKUP_SEMANTICS.
        try:
            self._handle = _winapi.CreateFile(str(self.root), 1, 7, 0, 3, 0x42000000, 0)
        except OSError:
            self.incomplete = True
            return self
        # 64 KiB is the largest notification buffer accepted over a Windows network share.
        self._buffer = ctypes.create_string_buffer(64 * 1024)
        self._poll()
        return self

    def _arm(self):
        self._request = _Overlapped()
        # File names (including rename and removal), size and last write; not reads or access time.
        self._pending = bool(
            _kernel.ReadDirectoryChangesW(
                self._handle,
                self._buffer,
                len(self._buffer),
                True,
                0x01 | 0x08 | 0x10,
                None,
                ctypes.byref(self._request),
                None,
            )
        )
        if not self._pending:
            self.incomplete = True

    def _receive(self, *, closing=False):
        request = ctypes.byref(self._request)
        if closing:
            _kernel.CancelIoEx(self._handle, request)
        size = wintypes.DWORD()
        if not _kernel.GetOverlappedResult(self._handle, request, ctypes.byref(size), closing):
            error = ctypes.get_last_error()
            if not closing and error == 996:  # ERROR_IO_INCOMPLETE
                return
            self._pending = False
            if not (closing and error == 995):  # ERROR_OPERATION_ABORTED
                self.incomplete = True
            return
        self._pending = False
        if not size.value:  # The kernel discarded an overflowing notification buffer.
            self.incomplete = True
            return
        offset = 0
        while offset < size.value:
            step, _, length = struct.unpack_from("<III", self._buffer, offset)
            start = offset + 12
            try:
                name = self._buffer[start : start + length].decode("utf-16-le").replace("\\", "/")
            except UnicodeDecodeError:
                self.incomplete = True
            else:
                if name not in self.names and name not in self._retained:
                    size_bytes = len(json.dumps(name, ensure_ascii=False).encode("utf-8"))
                    size_bytes += bool(self.names or self._retained)  # JSON list separator
                    if size_bytes <= self._remaining:
                        self._remaining -= size_bytes
                        self.names.add(name)
                    else:
                        self.incomplete = True
            if not step:
                break
            offset += step

    def _poll(self):
        from core.tool.shell import POLL_SECONDS

        if self._pending:
            self._receive()
        if not self._pending:
            self._arm()
        if self._pending:
            self._timer = asyncio.get_running_loop().call_later(POLL_SECONDS, self._poll)

    def __exit__(self, *_):
        if self._handle is None:
            return
        if self._timer is not None:
            self._timer.cancel()
        try:
            if self._pending:
                # Reap the outstanding request before releasing its storage, then drain any
                # events queued between its completion and the foreground command's exit.
                self._receive(closing=True)
                self._arm()
                if self._pending:
                    self._receive(closing=True)
        finally:
            _winapi.CloseHandle(self._handle)
