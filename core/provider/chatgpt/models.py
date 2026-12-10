# --------------------------------------------------------------------------
# Info      :   The models a ChatGPT plan can run, from ``GET https://api.openai.com/v1/models``.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The models a ChatGPT plan can run, from ``GET https://api.openai.com/v1/models``.

The documented shape is ``{"models": [{"slug", "display_name", "visibility", ...}]}`` and only ``visibility == "list"``
models are meant for a picker. The other fields (reasoning levels, context window, image input) are read when present
under the names Codex's own catalogs use, in either spelling; none of that was verified on a real account when this was
written (``docs/chatgpt-plan-harness.md`` section 4), so a model with no figures still works: no efforts means no
reasoning menu, no window means the context meter shows a dash.

``FALLBACK_MODELS`` is what the menu shows when the list cannot be read (offline, a refused request): ids Codex's
catalog is known to use. A fallback model the account cannot run fails with the server's error on the first message.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from core.provider.model import ModelInfo
from core.provider.openai.errors import ChatGPTError


SERVICE_TIER_LABELS = {"priority": "Fast", "ultrafast": "UltraFast"}


def speed_model_id(native: str, tier: str) -> str:
    """A saved Plan model option, independent of any one account's live catalogue scope."""
    return f"chatgpt:{native}@{tier}"


def split_speed_model(page_id: str) -> tuple[str, str] | None:
    if page_id.startswith("chatgpt:"):
        model, _, tier = page_id[8:].rpartition("@")
        if model and ":" not in model and "@" not in model and tier in SERVICE_TIER_LABELS:
            return model, tier
    return None


def _service_tiers(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    ids = {_text(entry.get("id") if isinstance(entry, Mapping) else entry) for entry in value}
    return tuple(tier for tier in SERVICE_TIER_LABELS if tier in ids)


FALLBACK_MODELS: tuple[ModelInfo, ...] = (
    ModelInfo(
        "gpt-6.1-sol",
        "GPT-6.1-Sol",
        ("low", "medium", "high", "xhigh"),
        "medium",
        description="Workhorse.",
    ),
    ModelInfo("gpt-6-astra", "GPT-6-Astra", ("low", "medium", "high", "xhigh"), "medium"),
    ModelInfo("gpt-6-luna", "GPT-6-Luna", ("low", "medium", "high"), "low", description="Fast."),
)


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _tokens(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return None
    return int(value)


def _first(entry: Mapping[str, Any], *names: str) -> Any:
    return next((entry[name] for name in names if entry.get(name) not in (None, "", [])), None)


def _effort(option: Any) -> str:
    if isinstance(option, Mapping):
        return _text(_first(option, "effort", "reasoning_effort", "reasoningEffort"))
    return _text(option)


def model_from_entry(entry: Any) -> ModelInfo | None:
    if not isinstance(entry, Mapping):
        return None
    model_id = _text(_first(entry, "slug", "id", "model"))
    if not model_id:
        return None
    levels = (
        _first(
            entry,
            "supported_reasoning_levels",
            "supported_reasoning_efforts",
            "supportedReasoningEfforts",
        )
        or ()
    )
    efforts = (
        tuple(dict.fromkeys(effort for effort in map(_effort, levels) if effort))
        if isinstance(levels, (list, tuple))
        else ()
    )
    modalities = _first(entry, "input_modalities", "inputModalities")
    return ModelInfo(
        id=model_id,
        display_name=_text(_first(entry, "display_name", "displayName")) or model_id,
        efforts=efforts,
        default_effort=_text(
            _first(
                entry,
                "default_reasoning_level",
                "default_reasoning_effort",
                "defaultReasoningEffort",
            )
        ),
        context_window=_tokens(
            _first(entry, "context_window", "contextWindow", "max_context_window")
        ),
        description=_text(entry.get("description")),
        supports_images=True
        if not isinstance(modalities, (list, tuple))
        else "image" in modalities,
        service_tiers=_service_tiers(entry.get("service_tiers")),
    )


def models_from_entries(entries: Iterable[Any]) -> list[ModelInfo]:
    """The models meant for a picker, in the server's order."""
    models: list[ModelInfo] = []
    seen: set[str] = set()
    for entry in entries:
        if isinstance(entry, Mapping):
            visibility = entry.get("visibility")
            if visibility not in (None, "list") or entry.get("hidden"):
                continue
        model = model_from_entry(entry)
        if model is not None and model.id not in seen:
            seen.add(model.id)
            models.append(model)
    return models


def models_from_result(result: Any) -> list[ModelInfo]:
    if isinstance(result, Mapping):
        entries = result.get("models")
        if not isinstance(entries, list):
            entries = result.get("data")
        return models_from_entries(entries or ())
    if isinstance(result, list):
        return models_from_entries(result)
    return []


MODELS_FRESH_SECONDS = 600.0


@dataclass(frozen=True, slots=True)
class TurnServiceTier:
    """An advertised tier bound to one model and paying account for a whole turn."""

    model: str
    tier: str
    client_id: str


class ChatGPTModels:
    def __init__(self, accounts, *, load, enabled, eligible, publish, clock):
        self.accounts, self.load, self.enabled, self.eligible = accounts, load, enabled, eligible
        self.publish, self._clock = publish, clock
        self._models: list[ModelInfo] | None = None
        self._models_at = 0.0
        self._models_for: str | None = None
        self._models_scope = uuid.uuid4().hex
        self._models_lock = asyncio.Lock()
        self.windows: dict[str, int] = {}

    def model_info(self, model_id: str) -> ModelInfo | None:
        return next((m for m in self._models or FALLBACK_MODELS if m.id == model_id), None)

    def model_window(self, model_id: str) -> int | None:
        return self.windows.get(model_id)

    def invalidate(self) -> None:
        self.windows.clear()
        self._models = None
        self._models_for = None
        self._models_scope = uuid.uuid4().hex

    def service_tier_scope(self) -> str:
        if not self.enabled() or self._models is None or not self._models_for:
            return ""
        active = self.accounts.active_id()
        account = self.accounts.get(active) if active == self._models_for else None
        return self._models_scope if account and account.signed_in and account.plan_enabled else ""

    def supports_service_tier(self, model: str, scope: str, tier: str) -> bool:
        info = (
            self.model_info(model)
            if scope and scope == self.service_tier_scope() and self.eligible(model)
            else None
        )
        return info is not None and tier in info.service_tiers

    async def turn_service_tier(self, model: str, scope: str, tier: str) -> TurnServiceTier | None:
        if not self.supports_service_tier(model, scope, tier):
            return None
        if self._clock() - self._models_at >= MODELS_FRESH_SECONDS:
            await self.list_models()
        if self.supports_service_tier(model, scope, tier) and self._models_for:
            return TurnServiceTier(model, tier, self._models_for)
        return None

    async def configured_service_tier(self, page_id: str) -> TurnServiceTier:
        """Resolve a saved selection against the active account, never against a cached desktop catalogue."""
        speed = split_speed_model(page_id)
        if speed is not None and self.enabled():
            model, tier = speed
            await self.list_models()
            scope = self.service_tier_scope()
            if self.supports_service_tier(model, scope, tier) and self._models_for:
                return TurnServiceTier(model, tier, self._models_for)
        raise ChatGPTError(
            "当前 ChatGPT 账号不支持所选速度档，请重新选择模型。", code="service_tier_unavailable"
        )

    async def list_models(self, *, refresh: bool = False) -> list[ModelInfo]:
        """The models the account can run (the documented list; the fallback when it cannot be read)."""
        async with self._models_lock:
            active = self.accounts.active_id()
            fresh = (
                self._models is not None
                and self._models_for == active
                and self._clock() - self._models_at < MODELS_FRESH_SECONDS
            )
            if fresh and not refresh:
                return list(self._models or ())
            if self._models_for != active:
                self.invalidate()
            scope = self._models_scope
            models = await self.load(active)
            if scope != self._models_scope or active != self.accounts.active_id():
                return []  # Account changed while this request was in flight; never publish its capabilities.
            old_tiers = {
                (model.id, tier) for model in self._models or () for tier in model.service_tiers
            }
            self._models, self._models_at, self._models_for = models, self._clock(), active
            # (a list that says nothing of a model's window, such as the fallback when the list could not be read,
            # does not make a window that was known unknown: compaction would stop while the page still shows it)
            for model in models:
                if model.context_window:
                    self.windows[model.id] = model.context_window
            if old_tiers - {(model.id, tier) for model in models for tier in model.service_tiers}:
                self.publish()  # Retire choices shown by the previous directory immediately.
            return list(models)
