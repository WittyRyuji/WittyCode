# --------------------------------------------------------------------------
# Info      :   Backend-neutral model capabilities shared by catalogs and execution.
# Author    :   WittyCode contributors
# Date      :   2026-12-11
# Guide     :   Backend parsers own discovery and account-scoped model choices.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Model metadata without an account, transport or backend dependency."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ModelInfo:
    id: str
    display_name: str
    efforts: tuple[str, ...] = ()
    default_effort: str = ""
    context_window: int | None = None
    description: str = ""
    supports_images: bool = True
    service_tiers: tuple[str, ...] = ()
