# --------------------------------------------------------------------------
# Info      :   Rasterize PDF pages for the desktop preview without a GUI toolkit.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-03
# Guide     :   Keep one bounded document in memory and serialize native PDF calls.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Headless PDF preview, separate from model-facing extraction with pypdf."""

from __future__ import annotations

import base64
import math
import os
from contextlib import closing
from pathlib import Path
from threading import RLock

import pypdfium2 as pdfium

from desktop.ui.media import files
from desktop.ui.media.pictures import encode

MIN_WIDTH = 240
MAX_WIDTH = 2400
MAX_PIXELS = 16_000_000
_MAX_AXIS = 16_000
_MAX_PAGES = 20_000
_LOCK = RLock()  # PDFium is not thread-safe, even for calls on different documents.


class PdfReader:
    """Cache the last opened preview without holding its source file on Windows."""

    def __init__(self) -> None:
        self._document: pdfium.PdfDocument | None = None
        self._key: tuple[Path, int, int, int, int] | None = None

    def close(self) -> None:
        """Release the cached native document and its backing bytes."""

        with _LOCK:
            document, self._document, self._key = self._document, None, None
            if document is not None:
                document.close()

    def pages(self, path: str) -> list[tuple[float, float]]:
        """Get the paper sizes for the renderer without decoding or drawing any page."""

        with _LOCK:
            document = self._open(Path(path))
            try:
                return [document.get_page_size(index) for index in range(len(document))]
            except pdfium.PdfiumError as error:
                raise files.FileProblem("media.pdf.dimensions") from error

    def page_image(self, path: str, page: int, width: int) -> str:
        """Render a single requested page on white paper with a hard pixel ceiling."""

        with _LOCK:
            document = self._open(Path(path))
            count = len(document)
            if not 0 <= page < count:
                raise files.FileProblem(
                    "media.pdf.range", params={"page": page + 1, "count": count}
                )
            try:
                with closing(document[page]) as source:
                    w, h = source.get_size()
                    scale = _scale(w, h, min(MAX_WIDTH, max(MIN_WIDTH, width)))
                    with closing(
                        source.render(scale=scale, fill_color=(255, 255, 255, 255))
                    ) as bitmap:
                        result = encode(bitmap.to_pil().convert("RGB"))
            except (pdfium.PdfiumError, OSError, ValueError) as error:
                raise files.FileProblem("media.pdf.render") from error
        return f"data:image/png;base64,{base64.b64encode(result).decode('ascii')}"

    def _open(self, path: Path) -> pdfium.PdfDocument:
        files.preview_size(path, "pdf")
        try:
            with path.open("rb") as handle:
                stat = os.fstat(handle.fileno())
                key = (path, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
                if stat.st_size > files.PREVIEW_PDF_BYTES:
                    raise files.FileProblem("media.pdf.size")
                if key == self._key and self._document is not None:
                    return self._document
                data = handle.read(files.PREVIEW_PDF_BYTES + 1)
        except OSError as error:
            raise files.FileProblem("media.pdf.read") from error
        if len(data) > files.PREVIEW_PDF_BYTES:
            raise files.FileProblem("media.pdf.size")
        self.close()
        try:
            document = pdfium.PdfDocument(data)
        except pdfium.PdfiumError as error:
            if getattr(error, "err_code", None) == 4:  # FPDF_ERR_PASSWORD
                raise files.FileProblem("media.pdf.password") from error
            raise files.FileProblem("media.pdf.invalid") from error
        count = len(document)
        if not 0 < count <= _MAX_PAGES:
            document.close()
            raise files.FileProblem("media.pdf.pages")
        self._document, self._key = document, key
        return document


def _scale(width: float, height: float, wanted: int) -> float:
    """Bound both axes and account for PDFium rounding each bitmap axis up."""

    if not (math.isfinite(width) and math.isfinite(height) and width > 0 and height > 0):
        raise files.FileProblem("media.pdf.page_size")
    scale = min(wanted / width, _MAX_AXIS / max(width, height))
    if (w := width * scale) * (h := height * scale) > MAX_PIXELS:
        scale *= math.sqrt(MAX_PIXELS / (w * h))
    scale = math.nextafter(scale, 0)
    while math.ceil(width * scale) * math.ceil(height * scale) > MAX_PIXELS:
        scale *= 0.99
    return scale
