"""Picture and PDF work for attachments: decode, shrink, thumbnails, PDF text.

``QImage``, ``QImageReader`` and ``QBuffer`` are QtGui classes that need neither a ``QApplication`` nor a
window, so everything here runs (and is tested) without a GUI. QtPdf is imported on first use because it
pulls in the whole PDF engine.
"""

from __future__ import annotations

import base64

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QSize, Qt
from PySide6.QtGui import QColor, QImage, QImageReader, QPainter

from desktop.core.prompt.attachment import MAX_SIDE, Thumbnail

THUMB_SIDE = 320
THUMB_QUALITY = 80


def _open(data: bytes) -> QBuffer:
    buffer = QBuffer()
    buffer.setData(QByteArray(data))
    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    return buffer


def probe_size(data: bytes) -> QSize | None:
    """Pixel size from the header, without decoding (``None``: not a picture Qt can read)."""
    buffer = _open(data)
    reader = QImageReader(buffer)
    if not reader.canRead():
        return None
    size = reader.size()
    return size if size.isValid() else None


def scaled(image: QImage, longest: int) -> QImage:
    if max(image.width(), image.height()) <= longest:
        return image
    return image.scaled(longest, longest, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)


def decode(data: bytes, *, at_most: int | None = None) -> QImage | None:
    """The picture (EXIF rotation applied); with ``at_most`` it is decoded at reduced size where the format allows."""
    buffer = _open(data)
    reader = QImageReader(buffer)
    reader.setAutoTransform(True)
    if at_most:
        size = reader.size()
        if size.isValid() and max(size.width(), size.height()) > at_most:
            reader.setScaledSize(size.scaled(at_most, at_most, Qt.AspectRatioMode.KeepAspectRatio))
    image = reader.read()
    if image.isNull():
        return None
    return scaled(image, at_most) if at_most else image


def encode(image: QImage, fmt: str, quality: int = -1) -> bytes:
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buffer, fmt, quality):
        return b""
    return bytes(buffer.data())


def gif_poster_png(data: bytes) -> bytes:
    """Read only the first GIF frame. PNG is a real still, with the original transparency."""
    image = decode(data, at_most=MAX_SIDE)
    return encode(image, "PNG") if image is not None else b""


def _flatten(image: QImage) -> QImage:
    """JPEG has no transparency: put the picture on white."""
    if not image.hasAlphaChannel():
        return image.convertToFormat(QImage.Format.Format_RGB32)
    flat = QImage(image.size(), QImage.Format.Format_RGB32)
    flat.fill(QColor("white"))
    painter = QPainter(flat)
    painter.drawImage(0, 0, image)
    painter.end()
    return flat


def is_transparent(image: QImage) -> bool:
    """Whether any pixel is not fully opaque (an RGBA screenshot usually is opaque)."""
    if not image.hasAlphaChannel():
        return False
    alpha = image.convertToFormat(QImage.Format.Format_Alpha8)
    rows, width, stride = alpha.height(), alpha.width(), alpha.bytesPerLine()
    view = memoryview(alpha.constBits())
    return any(min(view[row * stride : row * stride + width]) < 255 for row in range(rows))


def thumbnail_image(data: bytes, side: int = THUMB_SIDE) -> QImage | None:
    return decode(data, at_most=side)


def thumbnail(data: bytes, side: int = THUMB_SIDE) -> Thumbnail | None:
    """A small picture for the transcript page as a ``data:`` URI (``None`` when ``data`` cannot be decoded).

    JPEG, except for pictures with transparency, which stay PNG so that they do not turn black or white.
    """
    image = thumbnail_image(data, side)
    if image is None:
        return None
    if is_transparent(image):
        media_type, payload = "image/png", encode(image, "PNG")
    else:
        media_type, payload = "image/jpeg", encode(_flatten(image), "JPEG", THUMB_QUALITY)
    if not payload:
        return None
    uri = f"data:{media_type};base64,{base64.b64encode(payload).decode('ascii')}"
    return Thumbnail(uri, image.width(), image.height())
