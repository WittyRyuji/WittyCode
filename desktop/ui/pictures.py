# --------------------------------------------------------------------------
# Info      :   Decode bounded preview images without a desktop toolkit.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-03
# Guide     :   Check dimensions before loading pixels and never return a file URL.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Headless picture previews shared by the desktop bridge and attachment view."""

from __future__ import annotations

import base64
import gzip
import io
import zlib
from pathlib import Path

from PIL import Image, ImageOps

from desktop.core.files import PREVIEW_IMAGE_BYTES, FileProblem, image_bytes
from desktop.core.prompt.attachment import MAX_SIDE, PIXEL_LIMIT, Thumbnail

THUMB_SIDE = 320
MAX_PIXELS = 16_000_000
_LIMIT = "这张图片的像素太多，不能在侧栏里预览：用默认程序打开。"
_UNREADABLE = "这张图片不能在侧栏里预览：用默认程序打开。"
_ERRORS = (OSError, ValueError, SyntaxError, Image.DecompressionBombError)
_FORMATS = {
    ".tif": "TIFF",
    ".tiff": "TIFF",
    ".tga": "TGA",
    ".pbm": "PPM",
    ".pgm": "PPM",
    ".ppm": "PPM",
    ".xbm": "XBM",
    ".xpm": "XPM",
    ".icns": "ICNS",
}
_SAFE_RASTER = ("PNG", "GIF", "JPEG", "WEBP", "BMP", "AVIF", "ICO")


def _uri(kind: str, data: bytes) -> str:
    return f"data:{kind};base64,{base64.b64encode(data).decode('ascii')}"


def encode(image: Image.Image, kind: str = "PNG", **options: int) -> bytes:
    """Encode a decoded image to bytes; the renderer never opens the path itself."""

    with io.BytesIO() as output:
        image.save(output, kind, **options)
        return output.getvalue()


def _decode(data: bytes, formats: tuple[str, ...], *, pixels: int, side: int = 0) -> Image.Image:
    with Image.open(io.BytesIO(data), formats=list(formats)) as raw:
        if not raw.width or not raw.height or raw.width * raw.height > pixels:
            raise FileProblem(_LIMIT)
        if side and raw.format == "JPEG":
            raw.draft("RGB", (side, side))
        image = ImageOps.exif_transpose(raw)
        if side and max(image.size) > side:
            image.thumbnail((side, side), Image.Resampling.LANCZOS)
        return image


def thumbnail(data: bytes) -> Thumbnail | None:
    """Write a bounded JPEG for opaque images and a lossless PNG for alpha."""

    try:
        with _decode(data, _SAFE_RASTER, pixels=PIXEL_LIMIT**2, side=THUMB_SIDE) as image:
            alpha = image.convert("RGBA").getchannel("A").getextrema()[0] < 255
            body = (
                encode(image.convert("RGBA"))
                if alpha
                else encode(image.convert("RGB"), "JPEG", quality=80)
            )
            return Thumbnail(_uri("image/png" if alpha else "image/jpeg", body), *image.size)
    except (*_ERRORS, FileProblem):
        return None


def gif_poster_png(data: bytes) -> bytes:
    """Decode the first GIF frame only and keep its transparency."""

    try:
        with _decode(data, ("GIF",), pixels=MAX_PIXELS, side=MAX_SIDE) as image:
            return encode(image.convert("RGBA"))
    except (*_ERRORS, FileProblem):
        return b""


def _wbmp(data: bytes) -> Image.Image:
    """Decode the standard WBMP type-zero bitmap with a bounded multibyte header."""

    if not data.startswith(b"\0\0"):
        raise ValueError("Unsupported WBMP type")
    src = io.BytesIO(data)
    src.seek(2)

    def integer() -> int:
        value = 0
        for _ in range(4):
            raw = src.read(1)
            if not raw:
                break
            byte = raw[0]
            value = (value << 7) | (byte & 0x7F)
            if not byte & 0x80:
                if value:
                    return value
                break
        raise ValueError("Invalid WBMP dimension")

    width, height = integer(), integer()
    if width * height > MAX_PIXELS:
        raise FileProblem(_LIMIT)
    stride = (width + 7) // 8
    rows = src.read(stride * height + 1)
    if len(rows) != stride * height:
        raise ValueError("Invalid WBMP bitmap length")
    return Image.frombytes("1", (width, height), rows)


def converted_picture(path: str) -> str:
    """Convert a supported image; SVGZ becomes SVG for the sandboxed image element."""

    target = Path(path)
    data = image_bytes(target)
    suffix = target.suffix.lower()
    try:
        if suffix == ".svgz":
            with gzip.GzipFile(fileobj=io.BytesIO(data)) as source:
                svg = source.read(PREVIEW_IMAGE_BYTES + 1)
            if len(svg) > PREVIEW_IMAGE_BYTES:
                raise FileProblem("这张图片解压后太大，不能在侧栏里预览：用默认程序打开。")
            # Match plain SVG previews: this URI is only assigned to an image, not a document.
            if not svg or b"<svg" not in svg[:4096].lower().replace(b"\0", b""):
                raise ValueError("Not an SVG image")
            return _uri("image/svg+xml", svg)
        if suffix != ".wbmp" and suffix not in _FORMATS:
            raise ValueError("Unsupported preview format")
        image = (
            _wbmp(data)
            if suffix == ".wbmp"
            else _decode(data, (_FORMATS[suffix],), pixels=MAX_PIXELS)
        )
        with image:
            return _uri("image/png", encode(image.convert("RGBA")))
    except Image.DecompressionBombError as error:
        raise FileProblem(_LIMIT) from error
    except (*_ERRORS, EOFError, zlib.error) as error:
        raise FileProblem(_UNREADABLE) from error
