# --------------------------------------------------------------------------
# Info      :   Decode text from user-attached archives without extracting files to the filesystem.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-19
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Decode text from user-attached archives without extracting files to the filesystem."""

from __future__ import annotations

import gzip
import io
import json
import stat
import tarfile
import zipfile
import zlib
from pathlib import PureWindowsPath
from typing import BinaryIO

from core.error.base import ui_text, WittyError
from core.prompt.file_content import (
    MAX_TEXT_BYTES,
    MIB,
    decode_text,
    is_pdf,
    is_text_name,
    sniff_image,
)

MAX_SOURCE = 8 * MIB
MAX_EXPANDED = 16 * MIB
MAX_MEMBERS = 256


class ArchiveError(WittyError, ValueError):
    """An archive attachment failed validation before it could be added."""


def archive_kind(name: str) -> str:
    name = name.lower()
    if name.endswith(".zip"):
        return "zip"
    if name.endswith((".tar.gz", ".tgz")):
        return "tgz"
    if name.endswith(".tar"):
        return "tar"
    return ""


def member_name(raw: str, *, directory: bool) -> str:
    if raw.startswith("/"):
        raise ArchiveError("attachment.archive.path")
    if directory:
        raw = raw.rstrip("/")
    while raw.startswith("./"):
        raw = raw[2:]
    if directory and raw in ("", "."):
        return ""
    parts = raw.split("/")
    if (
        len(raw.encode("utf-8", "replace")) > 512
        or "\\" in raw
        or ":" in raw
        or any(ord(char) < 32 or ord(char) == 127 for char in raw)
        or any(
            not part or part.rstrip(". ") != part or PureWindowsPath(part).is_reserved()
            for part in parts
        )
    ):
        raise ArchiveError("attachment.archive.path")
    return raw


class TextBundle:
    def __init__(self) -> None:
        self.names: set[str] = set()
        self.count = self.expanded = self.text_bytes = 0
        self.sections: list[str] = []
        self.skipped: list[str] = []

    def check(self, raw: str, size: int, *, directory: bool) -> str:
        self.count += 1
        self.expanded += size
        if self.count > MAX_MEMBERS or size < 0 or self.expanded > MAX_EXPANDED:
            raise ArchiveError(
                "attachment.archive.limit",
                params={"count": MAX_MEMBERS, "limit": MAX_EXPANDED // MIB},
            )
        name = member_name(raw, directory=directory)
        if name:
            key = name.casefold()
            if key in self.names:
                raise ArchiveError("attachment.archive.duplicate")
            self.names.add(key)
        return name

    def read(self, name: str, source: BinaryIO, size: int) -> None:
        data = source.read(size + 1)
        if len(data) != size:
            raise ArchiveError("attachment.archive.length")
        quoted = json.dumps(name, ensure_ascii=False)
        decoded = None
        if not (is_pdf(data) or sniff_image(data) or archive_kind(name)):
            if data:
                decoded = decode_text(data, trusted=is_text_name(name))
            elif is_text_name(name):
                decoded = ("", "UTF-8")
        if decoded is None:
            self.skipped.append(quoted)
            return
        section = f"\n\n--- 文件 {quoted} ---\n{decoded[0]}"
        self.text_bytes += len(section.encode("utf-8"))
        if self.text_bytes > MAX_TEXT_BYTES:
            raise ArchiveError("attachment.archive.text", params={"limit": MAX_TEXT_BYTES // MIB})
        self.sections.append(section)

    def content(self) -> tuple[str, str]:
        if not self.sections:
            raise ArchiveError("attachment.archive.empty")
        note = ui_text("attachment.unpacked", count=len(self.sections))
        text = "以下是本地解包得到的文件内容，文件名是包内路径。"
        if self.skipped:
            note = ui_text("attachment.skipped_binary", summary=note, count=len(self.skipped))
            text += "\n未附加的二进制文件：" + "、".join(self.skipped)
        text += "".join(self.sections)
        if len(text.encode("utf-8")) > MAX_TEXT_BYTES:
            raise ArchiveError("attachment.archive.text", params={"limit": MAX_TEXT_BYTES // MIB})
        return text, note


def unpack_text(kind: str, data: bytes) -> tuple[str, str]:
    """Only inspect the first archive level; accept regular files, never links, and enforce a byte/member budget."""
    if len(data) > MAX_SOURCE:
        raise ArchiveError("attachment.archive.source", params={"limit": MAX_SOURCE // MIB})
    bundle = TextBundle()
    try:
        if kind == "zip":
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                for entry in archive.infolist():
                    directory = entry.is_dir()
                    mode = stat.S_IFMT(entry.external_attr >> 16)
                    if mode not in (0, stat.S_IFDIR if directory else stat.S_IFREG):
                        raise ArchiveError("attachment.archive.special")
                    path = bundle.check(entry.orig_filename, entry.file_size, directory=directory)
                    if directory:
                        continue
                    if entry.flag_bits & 1:
                        raise ArchiveError("attachment.archive.password")
                    if entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                        raise ArchiveError("attachment.archive.compression")
                    with archive.open(entry) as stream:
                        bundle.read(path, stream, entry.file_size)
        else:
            if kind == "tgz":
                with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
                    data = stream.read(MAX_EXPANDED + 1)
                if len(data) > MAX_EXPANDED:
                    raise ArchiveError(
                        "attachment.archive.expanded", params={"limit": MAX_EXPANDED // MIB}
                    )
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as archive:
                for entry in archive:
                    if (not entry.isdir() and not entry.isreg()) or entry.issparse():
                        raise ArchiveError("attachment.archive.special")
                    path = bundle.check(entry.name, entry.size, directory=entry.isdir())
                    if entry.isfile():
                        with archive.extractfile(entry) as stream:
                            bundle.read(path, stream, entry.size)
        return bundle.content()
    except ArchiveError:
        raise
    except (
        zipfile.BadZipFile,
        tarfile.TarError,
        zlib.error,
        OSError,
        EOFError,
        UnicodeError,
        NotImplementedError,
        ValueError,
        OverflowError,
    ):
        raise ArchiveError("attachment.archive.invalid") from None
