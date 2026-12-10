# --------------------------------------------------------------------------
# Info      :   Fusion seat capabilities.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-25
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Fusion seat capabilities. Catalog rows, settings validation and protocol contracts share this registry."""

from dataclasses import dataclass

from core.provider.chatgpt.models import split_speed_model


@dataclass(frozen=True)
class Backend:
    name: str
    prefix: str
    guarded: bool = False


BACKENDS = (
    Backend("plan", "chatgpt:"),
    Backend("api", "api:"),
    Backend("devin", "devin:", True),
    Backend("factory", "factory:", True),
)
PREFIXES = tuple(b.prefix for b in BACKENDS)
GUARDED = tuple(b.prefix for b in BACKENDS if b.guarded)


def backend_for(page_id: str) -> Backend | None:
    return next(
        (b for b in BACKENDS if page_id.startswith(b.prefix) and page_id[len(b.prefix) :].strip()),
        None,
    )


def native_model(page_id: str) -> str:
    speed = split_speed_model(page_id)
    return speed[0] if speed is not None else page_id.removeprefix("chatgpt:")
