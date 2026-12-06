# --------------------------------------------------------------------------
# Info      :   Small files with known contents, for the tests and the live check of attachments.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Small files with known contents, for the tests and the live check of attachments.

Nothing here is imported by the application itself.
"""

from __future__ import annotations

from collections.abc import Sequence

from PIL import Image, ImageDraw, ImageFont


def make_pdf(lines: Sequence[str]) -> bytes:
    """A one-page PDF whose text layer is exactly ``lines`` (Latin-1 text only, Helvetica, no embedded fonts).

    Written by hand so fixture generation does not depend on either production PDF reader.
    """

    def escape(line: str) -> str:
        return line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    operations = ["BT", "/F1 14 Tf", "72 720 Td", "18 TL"]
    for index, line in enumerate(lines):
        operations.append(f"({escape(line)}) Tj" if index == 0 else f"T* ({escape(line)}) Tj")
    operations.append("ET")
    stream = "\n".join(operations).encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    table = len(out)
    out += b"xref\n0 %d\n" % (len(objects) + 1) + b"0000000000 65535 f \n"
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        table,
    )
    return bytes(out)


def sample_picture(label: str = "TANGERINE-42", width: int = 640, height: int = 360) -> Image.Image:
    """Draw a red square, blue circle and large label on a yellow background."""

    image = Image.new("RGB", (width, height), "#fff3a0")
    painter = ImageDraw.Draw(image)
    painter.rectangle((width * 0.06, height * 0.10, width * 0.36, height * 0.55), fill="#d62828")
    painter.ellipse((width * 0.62, height * 0.08, width * 0.92, height * 0.56), fill="#1d4ed8")
    font = ImageFont.load_default(size=min(width // 8, max(6, height // 7)))
    painter.text((width / 2, height * 0.81), label, font=font, fill="#111111", anchor="mm")
    return image
