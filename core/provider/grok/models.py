# --------------------------------------------------------------------------
# Info      :   Normalize subscription capabilities and publish the signed-in model directory.
# Author    :   WittyCode contributors
# Date      :   2026-12-12
# Guide     :   Keep Grok subscription credentials and billing separate from Console keys.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from core.error.base import ui_text
from core.provider.model import ModelInfo
from core.provider.sources import GROK_PREFIX

_KNOWN_WINDOWS = {
    "grok-4.7": 500_000,
    "grok-4.3": 1_000_000,
    "grok-build": 128_000,
    "grok-build-0.1": 128_000,
}
# https://docs.x.ai/developers/model-capabilities/text/reasoning
_KNOWN_REASONING = {
    "grok-4.3": (("off", "low", "medium"), "low"),
    "grok-4.5": (("low", "medium", "high"), "high"),
    "grok-4.6": (("low", "medium", "high", "xhigh"), "high"),
    "grok-4.7": (("low", "medium", "high", "xhigh"), "high"),
}
_EFFORTS = ("off", "minimal", "low", "medium", "high", "xhigh")
_MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}")


def _positive(value: object) -> int | None:
    return value if type(value) is int and 0 < value <= 10_000_000 else None


def _effort(value: object) -> str:
    if isinstance(value, dict):
        value = value.get("value", value.get("id"))
    if not isinstance(value, str):
        return ""
    level = value.strip().lower()
    if level == "none":
        return "off"
    return level if level in _EFFORTS else ""


def _reasoning(
    model_id: str, listed: tuple[str, ...] | list[str] | None, default: str
) -> tuple[tuple[str, ...], str]:
    known, documented_default = _KNOWN_REASONING.get(
        model_id.lower().removesuffix("-latest"), ((), "")
    )
    if listed is None:
        levels = known
    else:
        normalized = {_effort(value) for value in listed}
        levels = tuple(level for level in (known or _EFFORTS) if level in normalized)
    preferred = (_effort(default), documented_default, *levels)
    return levels, next((level for level in preferred if level in levels), "")


@dataclass(frozen=True)
class _Model:
    id: str
    window: int
    images: bool
    reasoning_efforts: tuple[str, ...] | list[str] | None = (
        None  # old encrypted records have no catalog metadata
    )
    default_effort: str = ""

    def info(self) -> ModelInfo:
        efforts, default = _reasoning(self.id, self.reasoning_efforts, self.default_effort)
        return ModelInfo(
            GROK_PREFIX + self.id,
            self.id,
            efforts,
            default,
            self.window,
            ui_text("grok.model_summary", model=self.id),
            self.images,
        )


def _models(payload: dict[str, Any], access: str) -> tuple[_Model, ...]:
    rows = payload.get("data")
    result: dict[str, _Model] = {}
    for row in rows if isinstance(rows, list) else ():
        if not isinstance(row, dict) or row.get("supports_tools") is False:
            continue
        model = row.get("id") or row.get("model")
        if not isinstance(model, str) or not _MODEL_ID.fullmatch(model) or access in model:
            continue
        native = model.lower()
        if native.startswith("grok-imagine") or "multi-agent" in native:
            continue
        backend = row.get("api_backend") or row.get("apiBackend") or row.get("backend")
        if not (
            isinstance(backend, str)
            and backend.lower() in {"responses", "chat", "language"}
            or backend is None
            and native in _KNOWN_WINDOWS
        ):
            continue
        window = (
            _positive(row.get("context_window"))
            or _positive(row.get("contextWindow"))
            or _KNOWN_WINDOWS.get(native)
        )
        if window is not None:
            modalities = row.get("input_modalities")
            images = (
                "image" in modalities
                if isinstance(modalities, list)
                else row.get("supports_images") is True or native in {"grok-4.7", "grok-4.3"}
            )
            supports = row.get("supports_reasoning_effort", row.get("supportsReasoningEffort"))
            listed = row.get("reasoning_efforts", row.get("reasoningEfforts"))
            efforts = (
                tuple(e for value in listed if (e := _effort(value)))
                if isinstance(listed, list)
                else None
            )
            if supports is False:
                efforts = ()
            default = _effort(
                row.get("default_reasoning_effort", row.get("defaultReasoningEffort"))
            ) or next(
                (
                    _effort(value)
                    for value in (listed if isinstance(listed, list) else ())
                    if isinstance(value, dict) and value.get("default") is True
                ),
                "",
            )
            result.setdefault(model, _Model(model, window, images, efforts, default))
    return tuple(result.values())


class GrokModels:
    def __init__(self, reload: Callable[[], Awaitable[None]]) -> None:
        self._reload = reload
        self.rows: tuple[_Model, ...] = ()
        self._by_id: dict[str, ModelInfo] | None = None

    def replace(self, rows: tuple[_Model, ...]) -> None:
        self.rows = rows
        self.invalidate()

    def invalidate(self) -> None:
        self._by_id = None

    @property
    def available(self) -> dict[str, ModelInfo]:
        if self._by_id is None:
            self._by_id = {info.id: info for info in (row.info() for row in self.rows)}
        return self._by_id

    async def list_models(self, *, refresh: bool = False) -> list[ModelInfo]:
        if refresh:
            await self._reload()
        return list(self.available.values())

    def model_info(self, model_id: str) -> ModelInfo | None:
        return self.available.get(model_id)

    def model_window(self, model_id: str) -> int | None:
        model = self.model_info(model_id)
        return model.context_window if model is not None else None
