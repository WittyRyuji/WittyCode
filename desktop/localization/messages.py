# --------------------------------------------------------------------------
# Info      :   Read the desktop catalogs, one Markdown file per language.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   desktop/localization/<locale>.md, one `key: "JSON string"` per line; en-US is the base.
# Version   :   0.2 dev
# Changelog :   0.2 catalogs moved to Markdown files shared with the page; 0.1 first
# --------------------------------------------------------------------------
"""Localized text for the desktop boundary: the page, the window host, installation and profile setup."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from functools import cache
from pathlib import Path
from typing import Protocol

from core.error.base import Caption, WittyError, presenter

ROOT = Path(__file__).resolve().parent
BASE = "en-US"
KEY = re.compile(r"([a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*): (.+)")
ARG = re.compile(r"\{([a-z][a-z0-9_]*)\}")
LANGUAGE = re.compile(r"[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})*")
_LOG = logging.getLogger(__name__)


class CatalogError(WittyError, ValueError):
    """A catalog that a release must not ship."""


def read_catalog(text: str) -> dict[str, str]:
    """Parse one catalog; blank lines and `#` lines are ignored, everything else must be an entry."""

    result: dict[str, str] = {}
    for number, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        match = KEY.fullmatch(line)
        if match is None or match[1] in result:
            raise CatalogError("catalog.key", params={"line": number}, detail={"line": number})
        try:
            value = json.loads(match[2])
        except ValueError as error:
            raise CatalogError(
                "catalog.json", params={"line": number}, detail={"line": number}
            ) from error
        if (
            not isinstance(value, str)
            or not value.strip()
            or any(c in ARG.sub("", value) for c in "{}")
        ):
            raise CatalogError("catalog.text", params={"line": number}, detail={"line": number})
        result[match[1]] = value
    return result


def arguments(value: str) -> set[str]:
    return set(ARG.findall(value))


@cache
def catalogs(root: Path = ROOT) -> dict[str, dict[str, str]]:
    """Every language file next to this module, checked against the base: same keys, same arguments."""

    tables = {
        path.stem: read_catalog(path.read_text(encoding="utf-8"))
        for path in sorted(root.glob("*.md"))
    }
    if BASE not in tables:
        raise CatalogError("catalog.base", params={"base": BASE})
    base = tables[BASE]
    for language, table in tables.items():
        if not LANGUAGE.fullmatch(language):
            raise CatalogError("catalog.name", params={"locale": language})
        if table.keys() != base.keys():
            raise CatalogError("catalog.keys", params={"locale": language, "base": BASE})
        for key, value in table.items():
            if arguments(value) != arguments(base[key]):
                raise CatalogError(
                    "catalog.arguments", params={"locale": language, "entry": key, "base": BASE}
                )
    return tables


def language_of(requested: str | None = None, system: str | None = None) -> str:
    """An explicit supported language, else the system's when supported, else the base."""

    available = catalogs()
    for wanted in (requested, system):
        if not wanted:
            continue
        exact = next((name for name in available if name.lower() == wanted.lower()), None)
        family = next(
            (
                name
                for name in available
                if name.split("-")[0].lower() == wanted.split("-")[0].lower()
            ),
            None,
        )
        if exact or family:
            return exact or family
    return BASE


class LanguageProfile(Protocol):
    ui_language: str


_profile: ContextVar[LanguageProfile | None] = ContextVar("desktop_language_profile", default=None)


@contextmanager
def using_language(profile: LanguageProfile) -> Iterator[None]:
    """Bind one service's live preference, including tasks started before a language change."""
    token = _profile.set(profile)
    binding = presenter.set(caption)
    try:
        yield
    finally:
        presenter.reset(binding)
        _profile.reset(token)


def message(key: str, *, language: str | None = None, **values: object) -> str:
    """The text of a key in a language; a missing entry falls back to the base, then shows the key itself."""

    if language is None:
        profile = _profile.get()
        language = profile.ui_language if profile is not None else "zh-CN"
    tables = catalogs()
    template = tables[language_of(language)].get(key) or tables[BASE].get(key)
    if template is None:
        _LOG.warning("Missing catalog key %s", key)
        return key
    return ARG.sub(lambda match: str(values.get(match[1], match[0])), template)


def caption(key: str, **values: object) -> Caption:
    safe = {
        name: value.to_payload(caption)["ErrorMsg"] if isinstance(value, WittyError) else value
        for name, value in values.items()
    }
    text = Caption(_render(key, safe))
    text.key, text.values = key, safe
    return text


def _render(key: str, values: dict[str, object]) -> str:
    def display(value: object) -> object:
        if isinstance(value, tuple):
            separator = "\n" if key == "identity.problems" else message("common.list_separator")
            return separator.join(str(display(item)) for item in value)
        return current_text(value) if isinstance(value, Caption) else value

    return message(key, **{name: display(value) for name, value in values.items()})


def current_text(text: str) -> str:
    return _render(text.key, text.values) if isinstance(text, Caption) else text
