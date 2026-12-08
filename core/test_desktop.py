# --------------------------------------------------------------------------
# Info      :   Launch a foreground test command on a private Windows desktop.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-08
# Guide     :   Called by the managed test runner, never by the application.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""CreateProcessW with lpDesktop, which Python 3.11's subprocess does not expose."""

import ctypes as c
import os
import subprocess
import sys
from ctypes import wintypes as w
from uuid import uuid4


class Startup(c.Structure):
    _fields_ = [
        ("cb", w.DWORD),
        ("reserved", w.LPWSTR),
        ("desktop", w.LPWSTR),
        ("title", w.LPWSTR),
        *((name, w.DWORD) for name in ("x", "y", "cx", "cy", "cols", "rows", "fill", "flags")),
        ("show", w.WORD),
        ("size", w.WORD),
        ("reserved2", c.c_void_p),
        ("stdin", w.HANDLE),
        ("stdout", w.HANDLE),
        ("stderr", w.HANDLE),
    ]


class Process(c.Structure):
    _fields_ = [("process", w.HANDLE), ("thread", w.HANDLE), ("pid", w.DWORD), ("tid", w.DWORD)]


def main(argv: list[str]) -> int:
    import msvcrt

    user = c.WinDLL("user32", use_last_error=True)
    kernel = c.WinDLL("kernel32", use_last_error=True)
    name = "WittyCodeTest-" + uuid4().hex
    user.CreateDesktopW.restype = w.HANDLE
    desktop = user.CreateDesktopW(name, None, None, 0, 0x01FF, None)
    if not desktop:
        raise c.WinError(c.get_last_error())
    try:
        # This dedicated helper inherits only the runner's standard streams.
        startup = Startup(cb=c.sizeof(Startup), desktop=name, flags=0x100)
        for fd, field in enumerate(("stdin", "stdout", "stderr")):
            handle = msvcrt.get_osfhandle(fd)
            os.set_handle_inheritable(handle, True)
            setattr(startup, field, handle)
        child = Process()
        command = c.create_unicode_buffer(subprocess.list2cmdline(argv))
        if not kernel.CreateProcessW(
            None, command, None, None, True, 0, None, None, c.byref(startup), c.byref(child)
        ):
            raise c.WinError(c.get_last_error())
        kernel.CloseHandle(w.HANDLE(child.thread))
        try:
            process = w.HANDLE(child.process)
            while (wait := kernel.WaitForSingleObject(process, 200)) == 258:
                pass
            code = w.DWORD()
            if wait or not kernel.GetExitCodeProcess(process, c.byref(code)):
                raise c.WinError(c.get_last_error())
            return code.value
        finally:
            kernel.CloseHandle(w.HANDLE(child.process))
    finally:
        if not user.CloseDesktop(w.HANDLE(desktop)):
            raise c.WinError(c.get_last_error())


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
