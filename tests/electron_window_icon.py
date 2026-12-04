# --------------------------------------------------------------------------
# Info      :   Check a real Windows window against the checked-in app icon.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Pass the HWND of the Electron window owned by the test.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Read and compare the icon registered on the live HWND, not the page favicon."""

from __future__ import annotations

import ctypes
import os
import sys
from ctypes import wintypes as wt
from pathlib import Path

from PIL import Image

ICON_FILE = Path(__file__).resolve().parents[1] / "desktop/assets/icon.ico"


class _IconInfo(ctypes.Structure):
    _fields_ = [
        ("is_icon", wt.BOOL),
        ("x", wt.DWORD),
        ("y", wt.DWORD),
        ("mask", wt.HBITMAP),
        ("color", wt.HBITMAP),
    ]


class _Bitmap(ctypes.Structure):
    _fields_ = [
        ("kind", wt.LONG),
        ("width", wt.LONG),
        ("height", wt.LONG),
        ("row", wt.LONG),
        ("planes", wt.WORD),
        ("bits", wt.WORD),
        ("pixels", ctypes.c_void_p),
    ]


class _DibHeader(ctypes.Structure):
    _fields_ = [
        ("size", wt.DWORD),
        ("width", wt.LONG),
        ("height", wt.LONG),
        ("planes", wt.WORD),
        ("bits", wt.WORD),
        ("compression", wt.DWORD),
        ("byte_size", wt.DWORD),
        ("ppm_x", wt.LONG),
        ("ppm_y", wt.LONG),
        ("colors", wt.DWORD),
        ("important", wt.DWORD),
    ]


def _api(dll: object, name: str, result: object, *arguments: object):
    function = getattr(dll, name)
    function.argtypes, function.restype = arguments, result
    return function


def _window_handle(hwnd: int) -> int:
    send = _api(
        ctypes.windll.user32,
        "SendMessageTimeoutW",
        ctypes.c_ssize_t,
        wt.HWND,
        wt.UINT,
        wt.WPARAM,
        wt.LPARAM,
        wt.UINT,
        wt.UINT,
        ctypes.POINTER(ctypes.c_size_t),
    )
    result = ctypes.c_size_t()
    assert send(hwnd, 0x007F, 1, 0, 2, 2000, ctypes.byref(result)) and result.value
    return result.value  # Borrowed from the window, not owned by the test.


def _size(icon: int) -> tuple[int, int]:
    get_info = _api(
        ctypes.windll.user32, "GetIconInfo", wt.BOOL, wt.HICON, ctypes.POINTER(_IconInfo)
    )
    get_object = _api(
        ctypes.windll.gdi32, "GetObjectW", ctypes.c_int, wt.HGDIOBJ, ctypes.c_int, ctypes.c_void_p
    )
    delete = _api(ctypes.windll.gdi32, "DeleteObject", wt.BOOL, wt.HGDIOBJ)
    info, bitmap = _IconInfo(), _Bitmap()
    assert get_info(icon, ctypes.byref(info))
    try:
        assert get_object(info.color or info.mask, ctypes.sizeof(bitmap), ctypes.byref(bitmap))
        return bitmap.width, bitmap.height if info.color else bitmap.height // 2
    finally:
        for item in (info.color, info.mask):
            if item:
                delete(item)


def _draw(icon: int, size: tuple[int, int]) -> Image.Image:
    gdi = ctypes.windll.gdi32
    create_dc = _api(gdi, "CreateCompatibleDC", wt.HDC, wt.HDC)
    delete_dc = _api(gdi, "DeleteDC", wt.BOOL, wt.HDC)
    delete = _api(gdi, "DeleteObject", wt.BOOL, wt.HGDIOBJ)
    select = _api(gdi, "SelectObject", wt.HGDIOBJ, wt.HDC, wt.HGDIOBJ)
    create_dib = _api(
        gdi,
        "CreateDIBSection",
        wt.HBITMAP,
        wt.HDC,
        ctypes.POINTER(_DibHeader),
        wt.UINT,
        ctypes.POINTER(ctypes.c_void_p),
        wt.HANDLE,
        wt.DWORD,
    )
    draw = _api(
        ctypes.windll.user32,
        "DrawIconEx",
        wt.BOOL,
        wt.HDC,
        ctypes.c_int,
        ctypes.c_int,
        wt.HICON,
        ctypes.c_int,
        ctypes.c_int,
        wt.UINT,
        wt.HBRUSH,
        wt.UINT,
    )
    w, h = size
    assert 0 < w <= 1024 and 0 < h <= 1024
    header, pixels = _DibHeader(ctypes.sizeof(_DibHeader), w, -h, 1, 32), ctypes.c_void_p()
    dc = create_dc(None)
    assert dc
    try:
        bitmap = create_dib(dc, ctypes.byref(header), 0, ctypes.byref(pixels), None, 0)
        assert bitmap and pixels.value
        original = select(dc, bitmap)
        try:
            ctypes.memset(pixels, 0, w * h * 4)
            assert draw(dc, 0, 0, icon, w, h, 0, None, 3)
            return Image.frombytes("RGBA", size, ctypes.string_at(pixels, w * h * 4), "raw", "BGRA")
        finally:
            select(dc, original)
            delete(bitmap)
    finally:
        delete_dc(dc)


def main() -> int:
    """Compare native shell pixels and optionally retain only the icon itself."""

    handle = _window_handle(int(sys.argv[1]))
    size = _size(handle)
    user = ctypes.windll.user32
    load = _api(
        user,
        "LoadImageW",
        wt.HANDLE,
        wt.HINSTANCE,
        wt.LPCWSTR,
        wt.UINT,
        ctypes.c_int,
        ctypes.c_int,
        wt.UINT,
    )
    destroy = _api(user, "DestroyIcon", wt.BOOL, wt.HICON)
    expected = load(None, str(ICON_FILE), 1, *size, 0x0010)
    assert expected
    try:
        icon = _draw(handle, size)
        assert icon.tobytes() == _draw(expected, size).tobytes(), "Wrong Windows icon"
    finally:
        destroy(expected)
    if len(sys.argv) > 2 and sys.argv[2] == "--capture":
        icon.save(Path(os.environ["WITTYCODE_TEST_EVIDENCE"]) / "native-window-icon.png")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
