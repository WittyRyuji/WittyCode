# --------------------------------------------------------------------------
# Info      :   Check a real Windows window against the checked-in app icon.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Pass the HWND of the Electron window owned by the test.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Read the icon registered on the live HWND, not the React page favicon."""

from __future__ import annotations

import ctypes
import os
import sys
from ctypes import wintypes
from pathlib import Path

from PySide6.QtGui import QImage

WM_GETICON = 0x007F
ICON_BIG = 1
SMTO_ABORTIFHUNG = 2
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x0010
ICON_FILE = Path(__file__).resolve().parents[1] / "desktop/assets/icon.ico"


def _window_icon(hwnd: int) -> QImage:
    """Read the actual shell icon registered by Electron on its Windows HWND."""

    send = ctypes.windll.user32.SendMessageTimeoutW
    send.argtypes = [
        wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
        wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t),
    ]
    send.restype = ctypes.c_ssize_t
    handle = ctypes.c_size_t()
    found = send(hwnd, WM_GETICON, ICON_BIG, 0, SMTO_ABORTIFHUNG, 2000, ctypes.byref(handle))
    assert found and handle.value, "Windows did not report a custom window icon"
    icon = QImage.fromHICON(handle.value)
    assert not icon.isNull(), "Windows returned an unreadable window icon"
    return icon


def _expected_icon(size: tuple[int, int]) -> QImage:
    """Let Windows pick the matching size from the existing multi-size ICO."""

    user = ctypes.windll.user32
    user.LoadImageW.argtypes = [
        wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
        ctypes.c_int, ctypes.c_int, wintypes.UINT,
    ]
    user.LoadImageW.restype = wintypes.HANDLE
    user.DestroyIcon.argtypes = [wintypes.HANDLE]
    user.DestroyIcon.restype = wintypes.BOOL
    handle = user.LoadImageW(None, str(ICON_FILE), IMAGE_ICON, *size, LR_LOADFROMFILE)
    assert handle, "The WittyCode ICO could not be loaded by Windows"
    try:
        return QImage.fromHICON(handle)
    finally:
        user.DestroyIcon(handle)


def main() -> int:
    """Compare the shell pixels and retain only the icon pixels as visual proof."""

    icon = _window_icon(int(sys.argv[1]))
    expected = _expected_icon((icon.width(), icon.height()))
    rgba = QImage.Format.Format_RGBA8888
    assert icon.convertToFormat(rgba) == expected.convertToFormat(rgba), "Wrong Windows icon"
    if len(sys.argv) > 2 and sys.argv[2] == "--capture":
        evidence = Path(os.environ["WITTYCODE_TEST_EVIDENCE"])
        assert icon.save(str(evidence / "native-window-icon.png"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
