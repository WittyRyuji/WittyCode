# --------------------------------------------------------------------------
# Info      :   Own model capabilities, context windows and speed scopes for the active Plan account.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   An in-flight directory lookup cannot publish after the paying account has changed.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass

from core.provider.openai.errors import ChatGPTError
from core.provider.openai.models import (
    FALLBACK_MODELS,
    ChatGPTModel,
    split_speed_model,
)

MODELS_FRESH_SECONDS = 600.0


@dataclass(frozen=True, slots=True)
class TurnServiceTier:
    """An advertised tier bound to one model and paying account for a whole turn."""

    model: str
    tier: str
    client_id: str


class PlanDirectory:
    def __init__(self, accounts, *, load, enabled, eligible, publish, clock):
        self.accounts, self.load, self.enabled, self.eligible = accounts, load, enabled, eligible
        self.publish, self._clock = publish, clock
        self._models: list[ChatGPTModel] | None = None
        self._models_at = 0.0
        self._models_for: str | None = None
        self._models_scope = uuid.uuid4().hex
        self._models_lock = asyncio.Lock()
        self.windows: dict[str, int] = {}

    def model_info(self, model_id: str) -> ChatGPTModel | None:
        return next((m for m in self._models or FALLBACK_MODELS if m.id == model_id), None)

    def invalidate_models(self) -> None:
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

    async def list_models(self, *, refresh: bool = False) -> list[ChatGPTModel]:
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
                self.invalidate_models()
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
