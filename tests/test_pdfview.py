# --------------------------------------------------------------------------
# Info      :   Render actual synthetic PDF pages without importing a window toolkit.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Render actual synthetic PDF pages without importing a window toolkit."""

from __future__ import annotations

import base64
import io
import os
from pathlib import Path

import pytest
from PIL import Image
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, NameObject

from desktop.ui.media.files import FileProblem
from desktop.ui.media.documents import MAX_PIXELS, MAX_WIDTH, MIN_WIDTH, PdfReader


def write_pdf(path: Path, pages: int) -> None:
    """Write deterministic A4 pages with visibly distinct vector graphics."""

    writer = PdfWriter()
    for number in range(pages):
        page = writer.add_blank_page(width=595, height=842)
        graphics = DecodedStreamObject()
        graphics.set_data(f"0 0 0 rg {30 + number * 5} 400 160 30 re f\n".encode())
        page[NameObject("/Contents")] = writer._add_object(graphics)
    writer.write(path)


def decode(url: str) -> Image.Image:
    assert url.startswith("data:image/png;base64,")
    with Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1]))) as image:
        return image.convert("RGBA")


@pytest.fixture
def reader():
    found = PdfReader()
    yield found
    found.close()


def test_the_pages_have_the_sizes_of_the_document(tmp_path, reader):
    write_pdf(tmp_path / "a.pdf", 3)
    assert reader.pages(str(tmp_path / "a.pdf")) == [(595, 842)] * 3


def test_a_page_is_drawn_on_white_at_the_width_asked_for(tmp_path, reader):
    write_pdf(tmp_path / "a.pdf", 2)
    image = decode(reader.page_image(str(tmp_path / "a.pdf"), 0, 600))
    assert image.width == 600 and abs(image.height - round(600 * 842 / 595)) <= 1
    assert image.getpixel((2, 2)) == (255, 255, 255, 255)
    assert image.convert("L").getextrema() == (0, 255), "the graphics on the page are drawn"
    other = decode(reader.page_image(str(tmp_path / "a.pdf"), 1, 600))
    assert other.size == image.size and other.tobytes() != image.tobytes()
    if evidence := os.environ.get("WITTYCODE_TEST_EVIDENCE"):
        image.save(Path(evidence) / "pdf-preview-page.png")


def test_the_width_is_kept_between_the_limits_and_the_pixels_under_the_ceiling(tmp_path, reader):
    write_pdf(tmp_path / "a.pdf", 1)
    path = str(tmp_path / "a.pdf")
    assert decode(reader.page_image(path, 0, 10)).width == MIN_WIDTH
    big = decode(reader.page_image(path, 0, 100_000))
    assert big.width <= MAX_WIDTH and big.width * big.height <= MAX_PIXELS
    writer = PdfWriter()
    writer.add_blank_page(width=1000, height=14_000)
    writer.write(tmp_path / "poster.pdf")
    poster = decode(reader.page_image(str(tmp_path / "poster.pdf"), 0, MAX_WIDTH))
    assert poster.width < MAX_WIDTH and poster.width * poster.height <= MAX_PIXELS


def test_a_page_that_is_not_there_and_a_file_that_is_not_a_pdf_are_sentences(tmp_path, reader):
    write_pdf(tmp_path / "a.pdf", 2)
    (tmp_path / "bad.pdf").write_bytes(b"%PDF-1.4 this is not really a document")
    (tmp_path / "empty.pdf").write_bytes(b"")
    with pytest.raises(FileProblem, match="没有第 3 页（共 2 页）"):
        reader.page_image(str(tmp_path / "a.pdf"), 2, 600)
    with pytest.raises(FileProblem, match="没有第 0 页"):
        reader.page_image(str(tmp_path / "a.pdf"), -1, 600)
    for name in ("bad.pdf", "empty.pdf"):
        with pytest.raises(FileProblem):
            reader.pages(str(tmp_path / name))
    with pytest.raises(FileProblem, match="读不了"):
        reader.pages(str(tmp_path / "gone.pdf"))


def test_pdf_password_is_reported_without_a_crash(tmp_path, reader):
    writer = PdfWriter()
    writer.add_blank_page(width=595, height=842)
    writer.encrypt("synthetic fixture")
    path = tmp_path / "encrypted.pdf"
    writer.write(path)
    with pytest.raises(FileProblem, match="有密码"):
        reader.pages(str(path))


def test_a_changed_file_is_read_again_and_an_open_one_can_still_be_replaced(tmp_path, reader):
    path = tmp_path / "a.pdf"
    write_pdf(path, 1)
    assert len(reader.pages(str(path))) == 1
    write_pdf(path, 4)
    os.utime(path, ns=(1, path.stat().st_mtime_ns + 5_000_000_000))
    assert len(reader.pages(str(path))) == 4
    path.unlink()
    assert not path.exists()


def test_a_pdf_over_the_size_limit_is_refused_before_it_is_read(tmp_path, reader, monkeypatch):
    from desktop.ui.media import files

    write_pdf(tmp_path / "a.pdf", 1)
    monkeypatch.setattr(files, "PREVIEW_PDF_BYTES", 100)
    with pytest.raises(FileProblem, match="太大"):
        reader.pages(str(tmp_path / "a.pdf"))
