# --------------------------------------------------------------------------
# Info      :   Identify and decode individual files and archive members.
# Author    :   WittyCode contributors
# Date      :   2026-12-12
# Guide     :   Use the same signatures, size units and text decoding for both paths.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import codecs
import locale
from pathlib import PurePath

MIB = 1024 * 1024
MAX_TEXT_BYTES = MIB
"""Much lower than the SDK's 5 MiB on purpose: 1 MiB of text is already ~250k tokens, more than most context windows."""

TEXT_SUFFIXES = frozenset(
    """
    .txt .text .md .markdown .rst .adoc .org .log .csv .tsv .json .jsonl .ndjson .json5 .jsonc .yaml .yml .toml .ini .cfg
    .conf .config .env .properties .xml .xsd .xsl .xslt .html .htm .xhtml .svg .css .scss .sass .less .js .mjs .cjs .jsx
    .ts .tsx .py .pyi .pyw .ipynb .java .kt .kts .scala .groovy .gradle .c .h .cc .cpp .cxx .hpp .hh .hxx .cs .fs .go
    .rs .rb .php .pl .pm .lua .r .swift .m .mm .sql .sh .bash .zsh .fish .bat .cmd .ps1 .psm1 .psd1 .vb .vbs .dart .ex
    .exs .erl .hs .clj .cljs .lisp .el .vue .svelte .astro .tex .bib .diff .patch .gitignore .gitattributes .editorconfig
    .dockerfile .makefile .mk .cmake .proto .graphql .gql .tf .tfvars .lock .srt .vtt .sln .csproj .vcxproj .props
    .targets .manifest .reg .inf .plist .tmpl .j2 .jinja .cshtml .razor .asm .s .v .sv .vhd .nix .zig .nim .jl .ml .mli
    """.split()
)
TEXT_NAMES = frozenset(
    "makefile dockerfile license licence readme authors changelog notice copying procfile gemfile rakefile vagrantfile "
    "cmakelists.txt .gitignore .gitattributes .editorconfig .env .npmrc .prettierrc .eslintrc .babelrc".split()
)

_NATIVE_IMAGES = {
    b"\x89PNG\r\n\x1a\n": "image/png",
    b"\xff\xd8\xff": "image/jpeg",
    b"GIF87a": "image/gif",
    b"GIF89a": "image/gif",
}
_CONTROL_CHARACTERS = frozenset(range(32)) - {8, 9, 10, 12, 13, 27}
_SAMPLE = 8192


def sniff_image(data: bytes) -> str | None:
    """Media type of the four picture formats Droid takes, by signature."""
    for magic, media_type in _NATIVE_IMAGES.items():
        if data.startswith(magic):
            return media_type
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def is_pdf(data: bytes) -> bool:
    return data.startswith(b"%PDF-")


def is_text_name(name: str) -> bool:
    lowered = name.lower()
    return (
        lowered in TEXT_NAMES
        or PurePath(lowered).suffix in TEXT_SUFFIXES
        or lowered in TEXT_SUFFIXES
    )


def _decode_with(data: bytes, encoding: str, partial: bool) -> str:
    if not partial:
        return data.decode(encoding)
    return codecs.getincrementaldecoder(encoding)().decode(data, final=False)


def _legacy_decode(data: bytes, partial: bool) -> tuple[str, str]:
    """The file is a text file but not UTF-8: try the machine's ANSI code page, then GB18030, then give up gracefully."""
    for encoding in dict.fromkeys((locale.getpreferredencoding(False), "gb18030")):
        try:
            return _decode_with(data, encoding, partial), codecs.lookup(encoding).name.upper()
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace"), "UTF-8"


def decode_text(
    data: bytes, *, trusted: bool = False, partial: bool = False
) -> tuple[str, str] | None:
    """Text and the name of the encoding it was read with, or ``None`` when ``data`` is not text.

    UTF-8 (with or without BOM) and UTF-16 with BOM are always accepted. ``trusted`` (the file name says
    it is a text or source file) also takes the machine's legacy code page (GBK on Chinese Windows) and
    GB18030, and as a last resort UTF-8 with replacement characters; untrusted data must decode cleanly.
    ``partial`` means ``data`` is only the beginning of a file, so a character cut off at the end is fine.
    """
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        try:
            text, encoding = _decode_with(data, "utf-16", partial), "UTF-16"
        except UnicodeDecodeError:
            return None
    elif b"\x00" in data[:_SAMPLE]:
        return None
    else:
        try:
            text, encoding = _decode_with(data, "utf-8-sig", partial), "UTF-8"
        except UnicodeDecodeError:
            if not trusted:
                return None
            text, encoding = _legacy_decode(data, partial)
    sample = text[:_SAMPLE]
    if (
        sample
        and sum(1 for char in sample if ord(char) in _CONTROL_CHARACTERS) / len(sample) > 0.02
    ):
        return None
    return text, encoding
