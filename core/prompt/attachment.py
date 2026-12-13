# --------------------------------------------------------------------------
# Info      :   Classify, normalize, and bound explicit message attachments.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Call this for user-selected uploads, never for preview or tool authorization.
# Version   :   0.1 dev
# Changelog :   0.1 move attachment preparation into the headless prompt package
# --------------------------------------------------------------------------
"""User-selected image, PDF, and text attachments independent of window and tool access."""

from __future__ import annotations

import stat
import struct
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from io import BytesIO
from pathlib import Path, PurePath

from PIL import Image, ImageOps

from core.error.base import WittyError
from core.prompt.file_content import (
    MAX_TEXT_BYTES,
    MIB,
    decode_text,
    is_pdf,
    is_text_name,
    sniff_image,
)


SOFT_ATTACHMENTS = 10
SOFT_TOTAL_BYTES = 20 * MIB
"""What one message usually holds. More is the user's call: they are told by how much and confirm (``Overage``); nothing
is refused or dropped for it. Our own figures, not a limit anyone upstream was found to enforce."""
HARD_ATTACHMENTS = 50
HARD_TOTAL_BYTES = 200 * MIB
"""Not asked about: past this a drop or a paste is a slip (a folder dragged in by mistake) and every file would sit in
memory, be base64-encoded by the page and sent through the bridge. Five times what one message usually holds."""
MAX_IMAGE_BYTES = 5 * MIB
"""The SDK refuses pictures (and text) above this."""
MAX_PDF_BYTES = 3 * MIB
MAX_SOURCE_BYTES = 64 * MIB
"""Largest file that is even looked at (a picture can be shrunk, anything else must be far smaller)."""
MAX_PARSED_PDF_CHARS = 400_000
DEFAULT_PROMPT = "请查看附件。"
"""What is sent when only attachments were given: Droid needs a non-empty prompt."""

IMAGE = "image"
TEXT = "text"
PDF = "pdf"


@dataclass(frozen=True, slots=True, eq=False, weakref_slot=True)
class Attachment:
    """By identity (``eq=False``), and weakly referable: the desktop keeps a thumbnail per attachment *object* and lets
    it go with the attachment (ids are only unique within one conversation's transcript)."""

    kind: str
    name: str
    data: bytes = b""
    """Pictures: the encoded picture that is sent. PDFs: the file. Text files keep ``text`` instead."""
    media_type: str = ""
    size: int | None = None
    """Bytes that are sent (``None``: unknown, e.g. a PDF of a saved session, which Droid keeps without its content)."""
    text: str = ""
    parsed_text: str | None = None
    note: str = ""
    """Short remark for the user, e.g. that a picture was compressed."""
    path: str = ""
    id: str = ""
    """Set by the transcript so the page can ask for a preview."""

    @property
    def badge(self) -> str:
        if self.kind == PDF:
            return "PDF"
        if self.kind == IMAGE:
            return "IMG"
        return (PurePath(self.name).suffix.lstrip(".") or "TXT").upper()[:4]

    @property
    def meta(self) -> str:
        """The line under the name: size and note."""
        return " · ".join(part for part in (format_size(self.size), self.note) if part)

    def slim(self) -> Attachment:
        """What the transcript keeps, so that an engine change can offer to hand it over (``core/handoff``): pictures stay
        (preview, thumbnail, and the picture itself); text files keep their text; a PDF keeps the text taken out of it
        and loses its bytes, unless there is no text (a scan): then the file is all there is to hand over.
        The page never gets any of it (``viewmodel.attachment_json`` sends the chip only)."""
        if self.kind == IMAGE:
            return self
        if self.kind == PDF and not (self.parsed_text or "").strip():
            return self
        return replace(self, data=b"")


@dataclass(frozen=True, slots=True)
class Rejection:
    name: str
    error: WittyError
    path: str = ""
    """The file's location; when set the user can have it inserted into the prompt instead."""


@dataclass(frozen=True, slots=True)
class Thumbnail:
    """A picture shrunk for the transcript page: a ``data:`` URI and the size of the shrunken picture in pixels."""

    uri: str
    width: int
    height: int


def format_size(size: int | None) -> str:
    if size is None:
        return ""
    if size < 1024:
        return f"{size} B"
    if size < MIB:
        return f"{size / 1024:.1f} KB"
    return f"{size / MIB:.1f} MB"


# --------------------------------------------------------------------------- building


def image_attachment(
    name: str, data: bytes, media_type: str, *, note: str = "", path: str = ""
) -> Attachment:
    return Attachment(
        kind=IMAGE,
        name=name,
        data=data,
        media_type=media_type,
        size=len(data),
        note=note,
        path=path,
    )


def text_attachment(name: str, text: str, *, note: str = "", path: str = "") -> Attachment:
    return Attachment(
        kind=TEXT,
        name=name,
        text=text,
        media_type="text/plain",
        size=len(text.encode("utf-8", "replace")),
        note=note,
        path=path,
    )


def pdf_attachment(
    name: str, data: bytes, *, parsed_text: str | None = None, note: str = "", path: str = ""
) -> Attachment:
    return Attachment(
        kind=PDF,
        name=name,
        data=data,
        media_type="application/pdf",
        size=len(data),
        parsed_text=parsed_text,
        note=note,
        path=path,
    )


def image_size(data: bytes) -> tuple[int, int] | None:
    """Pixel size of an encoded picture, read from its header alone (``None``: not recognized or damaged)."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        if len(data) >= 24 and data[12:16] == b"IHDR":
            return struct.unpack(">I", data[16:20])[0], struct.unpack(">I", data[20:24])[0]
        return None
    if data[:6] in (b"GIF87a", b"GIF89a"):
        if len(data) >= 10:
            return struct.unpack("<H", data[6:8])[0], struct.unpack("<H", data[8:10])[0]
        return None
    if data.startswith(b"\xff\xd8"):
        return _jpeg_size(data)
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return _webp_size(data)
    return None


def _jpeg_size(data: bytes) -> tuple[int, int] | None:
    at = 2  # after the FFD8 opening marker
    while at + 4 <= len(data):
        if data[at] != 0xFF:
            return None
        marker = data[at + 1]
        if marker == 0xFF:  # fill bytes precede the real marker
            at += 1
            continue
        if marker in (0x01, 0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:  # markers without a payload
            at += 2
            continue
        length = struct.unpack(">H", data[at + 2 : at + 4])[0]
        if length < 2 or at + 2 + length > len(data):
            return None
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):  # a start-of-frame segment
            if length >= 7:
                return struct.unpack(">H", data[at + 7 : at + 9])[0], struct.unpack(
                    ">H", data[at + 5 : at + 7]
                )[0]
            return None
        at += 2 + length
    return None


def _webp_size(data: bytes) -> tuple[int, int] | None:
    if len(data) < 30:
        return None
    chunk, payload = data[12:16], data[20:]
    if chunk == b"VP8X" and len(payload) >= 10:  # extended: canvas size minus one, 24-bit each
        return int.from_bytes(payload[4:7], "little") + 1, int.from_bytes(
            payload[7:10], "little"
        ) + 1
    if (
        chunk == b"VP8L" and len(payload) >= 5 and payload[0] == 0x2F
    ):  # lossless: 14-bit sizes packed after the 0x2F byte
        bits = int.from_bytes(payload[1:5], "little")
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    if (
        chunk == b"VP8 " and len(payload) >= 10 and payload[3:6] == b"\x9d\x01\x2a"
    ):  # lossy: after the start code
        return struct.unpack("<H", payload[6:8])[0] & 0x3FFF, struct.unpack("<H", payload[8:10])[
            0
        ] & 0x3FFF
    return None


def unique_name(name: str, taken: Iterable[str]) -> str:
    """``name`` or, when it is in use, ``name (2)``, ``name (3)`` ... (the extension stays last)."""
    used = set(taken)
    if name not in used:
        return name
    path = PurePath(name)
    stem, suffix = (path.stem, path.suffix) if path.suffix else (name, "")
    number = 2
    while f"{stem} ({number}){suffix}" in used:
        number += 1
    return f"{stem} ({number}){suffix}"


# --------------------------------------------------------------------------- limits


def admit(
    existing: Sequence[Attachment], candidates: Iterable[Attachment]
) -> tuple[list[Attachment], list[Rejection]]:
    """Split ``candidates`` into those that fit next to ``existing`` under the safety ceiling (``HARD_*``) and the rest.
    Going past what a message usually holds (``SOFT_*``) is no reason to refuse: see ``overage``."""
    accepted: list[Attachment] = []
    rejected: list[Rejection] = []
    count = len(existing)
    total = sum(item.size or 0 for item in existing)
    for item in candidates:
        size = item.size or 0
        if count >= HARD_ATTACHMENTS:
            rejected.append(
                Rejection(
                    item.name,
                    WittyError("attachment.count", params={"limit": HARD_ATTACHMENTS}),
                    item.path,
                )
            )
        elif total + size > HARD_TOTAL_BYTES:
            rejected.append(
                Rejection(
                    item.name,
                    WittyError(
                        "attachment.total",
                        params={"limit": HARD_TOTAL_BYTES // MIB, "size": format_size(total)},
                    ),
                    item.path,
                )
            )
        else:
            accepted.append(item)
            count += 1
            total += size
    return accepted, rejected


@dataclass(frozen=True, slots=True)
class Overage:
    """What a message holds beyond what one usually does (``SOFT_*``): the user decides whether to send it anyway."""

    count: int
    """How many attachments the message would hold."""
    total: int
    """Their size together, in bytes."""

    @property
    def files(self) -> int:
        return max(0, self.count - SOFT_ATTACHMENTS)

    @property
    def bytes(self) -> int:
        return max(0, self.total - SOFT_TOTAL_BYTES)

    @property
    def over(self) -> bool:
        return self.files > 0 or self.bytes > 0

    @property
    def beyond_ceiling(self) -> bool:
        """Past the safety ceiling (``HARD_*``): not a question, it is refused."""
        return self.count > HARD_ATTACHMENTS or self.total > HARD_TOTAL_BYTES

    def describe(self) -> str:
        """By how much, in the words the page uses as well (``desktop/frontend/src/lib/carry.ts``): ``""`` when not over."""
        if not self.over:
            return ""
        parts = []
        if self.files:
            parts.append(f"多 {self.files} 个文件")
        if self.bytes:
            parts.append(f"多 {format_size(self.bytes)}")
        return (
            f"比一条消息通常带的量{'、'.join(parts)}"
            f"（这条消息有 {self.count} 个附件、{format_size(self.total)}；通常最多 {SOFT_ATTACHMENTS} 个、{SOFT_TOTAL_BYTES // MIB} MB）"
        )


def overage(attachments: Iterable[Attachment]) -> Overage:
    """What a message with these attachments holds against what one usually does."""
    items = list(attachments)
    return Overage(len(items), sum(item.size or len(item.data) for item in items))


def too_many(o: Overage) -> str:
    """The sentence for a message past the safety ceiling (``HARD_*``)."""
    return (
        f"附件太多了：一条消息最多 {HARD_ATTACHMENTS} 个、{HARD_TOTAL_BYTES // MIB} MB，"
        f"现在有 {o.count} 个、{format_size(o.total)}：再多多半是误操作，请分几条消息发。"
    )


def insertable_path(path: str) -> str:
    """A path as it is typed into the prompt (quoted when it contains spaces)."""
    return f'"{path}"' if any(char.isspace() for char in path) else path


# --------------------------------------------------------------------------- messages written by other programs


def is_system_reminder(text: str) -> bool:
    """A text block an agent added to a message by itself (``<system-reminder>``), not something the user wrote."""
    stripped = text.strip()
    return stripped.startswith("<system-reminder>") and stripped.endswith("</system-reminder>")


PASTED_NAME = "粘贴的图片"
COMPRESSED = "已压缩"
TRUNCATED = "\n[…已截断]"
MAX_SIDE = 2048
PIXEL_LIMIT = 8000
_MAX_IMAGE_PIXELS = PIXEL_LIMIT**2
_MAX_PDF_PAGES = 512
_FIRST_READ = max(MAX_TEXT_BYTES, MAX_PDF_BYTES) + 1
_IMAGE_ERRORS = (OSError, ValueError, SyntaxError, Image.DecompressionBombError)


@dataclass(slots=True)
class Loaded:
    """Collect accepted and refused entries without changing their order within each group."""

    attachments: list[Attachment] = field(default_factory=list)
    rejections: list[Rejection] = field(default_factory=list)

    def add(self, outcome: Attachment | Rejection) -> None:
        """Append one result to its corresponding group."""

        if isinstance(outcome, Rejection):
            self.rejections.append(outcome)
        else:
            self.attachments.append(outcome)


def _encoded(image: Image.Image, format_name: str, **kwargs: int) -> bytes:
    """Encode into memory without creating a file beside the original."""

    output = BytesIO()
    image.save(output, format_name, **kwargs)
    return output.getvalue()


def _fit_image(image: Image.Image, *, lossless: bool) -> tuple[bytes, str, bool] | None:
    """Prefer lossless conversion, then reduce dimensions and JPEG quality as needed."""

    image = ImageOps.exif_transpose(image)
    image = image.convert("RGBA" if image.has_transparency_data else "RGB")
    if lossless and max(image.size) <= PIXEL_LIMIT:
        data = _encoded(image, "PNG")
        if len(data) <= MAX_IMAGE_BYTES:
            return data, "image/png", False
    if max(image.size) > MAX_SIDE:
        image.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
        if lossless:
            data = _encoded(image, "PNG")
            if len(data) <= MAX_IMAGE_BYTES:
                return data, "image/png", True
    flat = Image.new("RGB", image.size, "white")
    flat.paste(image, mask=image.getchannel("A") if image.mode == "RGBA" else None)
    for quality in (90, 80, 70, 60, 50, 40):
        data = _encoded(flat, "JPEG", quality=quality)
        if len(data) <= MAX_IMAGE_BYTES:
            return data, "image/jpeg", True
    for side in (1536, 1024, 768, 512):
        if max(flat.size) <= side:
            continue
        flat.thumbnail((side, side), Image.Resampling.LANCZOS)
        data = _encoded(flat, "JPEG", quality=40)
        if len(data) <= MAX_IMAGE_BYTES:
            return data, "image/jpeg", True
    return None


def _may_be_picture(head: bytes) -> bool:
    """Recognize a supported picture without reading the rest of an unrelated file."""

    if head.startswith((b"BM", b"II*\0", b"MM\0*", b"\0\0\1\0")):
        return True
    try:
        with Image.open(BytesIO(head)):
            return True
    except _IMAGE_ERRORS:
        return False


def _picture(name: str, where: str, data: bytes, media_type: str) -> Attachment | Rejection:
    """Retain admissible native bytes; convert or shrink other recognized images."""

    try:
        with Image.open(BytesIO(data)) as image:
            width, height = image.size
            if not width or not height or width * height > _MAX_IMAGE_PIXELS:
                return Rejection(name, WittyError("attachment.image"), where)
            if media_type and max(image.size) <= PIXEL_LIMIT and len(data) <= MAX_IMAGE_BYTES:
                image.verify()
                return image_attachment(name, data, media_type, path=where)
            fitted = _fit_image(image, lossless=media_type != "image/jpeg")
    except _IMAGE_ERRORS:
        return Rejection(name, WittyError("attachment.image"), where)
    if fitted is None:
        ceiling = MAX_IMAGE_BYTES // MIB
        return Rejection(
            name, WittyError("attachment.image_size", params={"limit": ceiling}), where
        )
    payload, fitted_type, compressed = fitted
    note = COMPRESSED if media_type or compressed else "已转为 PNG"
    return image_attachment(name, payload, fitted_type, note=note, path=where)


def pdf_text(data: bytes, *, limit: int = MAX_PARSED_PDF_CHARS) -> str | None:
    """Extract a bounded text layer; scans, encrypted and damaged files keep only bytes."""

    from pypdf import PdfReader

    parts: list[str] = []
    remaining = limit
    truncated = False
    try:
        reader = PdfReader(BytesIO(data))
        if reader.is_encrypted:
            return None
        for index, page in enumerate(reader.pages):
            if index == _MAX_PDF_PAGES:
                truncated = True
                break
            text = page.extract_text().replace("\r\n", "\n").replace("\r", "\n").strip()
            if not text:
                continue
            if parts:
                text = "\n\n" + text
            if len(text) > remaining:
                parts.append(text[:remaining])
                truncated = True
                break
            parts.append(text)
            remaining -= len(text)
    except Exception:
        # The upload can still carry the original even if its optional text layer cannot be parsed.
        return None
    return ("".join(parts) + (TRUNCATED if truncated else "")) if parts else None


def _classify(
    name: str, where: str, size: int, head: bytes, rest: Callable[[], bytes]
) -> Attachment | Rejection:
    """Use the same byte signatures and caps for disk and renderer input."""

    from core.prompt import archive_attachments

    def whole() -> bytes:
        """Read at most the admitted size and reject files that grow or shrink while read."""

        data = head if len(head) == size else head + rest()
        if len(data) != size:
            raise OSError("attachment size changed while reading")
        return data

    if is_pdf(head):
        if size > MAX_PDF_BYTES:
            reason = WittyError(
                "attachment.pdf_size",
                params={"size": format_size(size), "limit": MAX_PDF_BYTES // MIB},
            )
            return Rejection(name, reason, where)
        data = whole()
        return pdf_attachment(name, data, parsed_text=pdf_text(data), path=where)
    if media_type := sniff_image(head):
        return _picture(name, where, whole(), media_type)
    if kind := archive_attachments.archive_kind(name):
        if size > archive_attachments.MAX_SOURCE:
            reason = archive_attachments.ArchiveError(
                "attachment.archive.source", params={"limit": archive_attachments.MAX_SOURCE // MIB}
            )
            return Rejection(name, reason, where)
        try:
            text, note = archive_attachments.unpack_text(kind, whole())
        except archive_attachments.ArchiveError as error:
            return Rejection(name, error, where)
        return text_attachment(name, text, note=note, path=where)
    trusted = is_text_name(name)
    text = decode_text(head, trusted=trusted, partial=len(head) < size) if trusted else None
    if text is None and _may_be_picture(head):
        picture = _picture(name, where, whole(), "")
        if isinstance(picture, Attachment) or picture.error.reason != "attachment.image":
            return picture
    if not trusted:
        text = decode_text(head, partial=len(head) < size)
    if text is None:
        return Rejection(name, WittyError("attachment.binary"), where)
    if size > MAX_TEXT_BYTES:
        reason = WittyError(
            "attachment.text_size",
            params={"size": format_size(size), "limit": MAX_TEXT_BYTES // MIB},
        )
        return Rejection(name, reason, where)
    if len(head) != size:
        raise OSError("attachment size changed while reading")
    content, encoding = text
    note = "" if encoding in ("UTF-8", "UTF-16") else f"按 {encoding} 读取"
    return text_attachment(name, content, note=note, path=where)


def load_path(path: str | Path) -> Attachment | Rejection:
    """Prepare a file explicitly selected by the user without granting tool access."""

    file = Path(path)
    where = str(file.absolute())
    name = file.name or where
    try:
        info = file.stat()
    except OSError:
        return Rejection(name, WittyError("attachment.missing"))
    if stat.S_ISDIR(info.st_mode):
        return Rejection(name, WittyError("attachment.folder"), where)
    if not stat.S_ISREG(info.st_mode):
        return Rejection(name, WittyError("attachment.special"), where)
    size = info.st_size
    if size == 0:
        return Rejection(name, WittyError("attachment.empty"))
    if size > MAX_SOURCE_BYTES:
        reason = WittyError(
            "attachment.size", params={"size": format_size(size), "limit": MAX_SOURCE_BYTES // MIB}
        )
        return Rejection(name, reason, where)
    try:
        with file.open("rb") as handle:
            head = handle.read(min(size, _FIRST_READ))
            return _classify(name, where, size, head, lambda: handle.read(size - len(head) + 1))
    except OSError:
        return Rejection(name, WittyError("attachment.read"), where)


def load_bytes(name: str, data: bytes) -> Attachment | Rejection:
    """Prepare uploaded bytes with no implied filesystem path."""

    name = name.strip() or PASTED_NAME
    size = len(data)
    if size == 0:
        return Rejection(name, WittyError("attachment.empty"))
    if size > MAX_SOURCE_BYTES:
        reason = WittyError(
            "attachment.size", params={"size": format_size(size), "limit": MAX_SOURCE_BYTES // MIB}
        )
        return Rejection(name, reason)
    return _classify(name, "", size, data[:_FIRST_READ], lambda: data[_FIRST_READ:])


def load_paths(paths: Sequence[str | Path], *, room: int = HARD_ATTACHMENTS) -> Loaded:
    """Open only explicitly selected files within the remaining per-message room."""

    loaded = Loaded()
    for index, path in enumerate(paths):
        if index < max(room, 0):
            loaded.add(load_path(path))
        else:
            file = Path(path)
            where = str(file.absolute())
            loaded.add(
                Rejection(
                    file.name or where,
                    WittyError("attachment.count", params={"limit": HARD_ATTACHMENTS}),
                    where,
                )
            )
    return loaded
