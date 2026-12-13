# --------------------------------------------------------------------------
# Info      :   The models of a Devin account, as ACP reports them.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The models of a Devin account, as ACP reports them.

A session's ``configOptions`` hold a ``model`` select (the ids the account may use: about fifty families, and seventy
``fusion-…-sidekick-…`` pairings of two models that are left out here), a ``thought_level`` select that exists only for
models that think (its values differ per model, ``none`` … ``max``) and a ``speed`` select. Choosing a model resets
``thought_level`` to that model's own default, so the levels each model offers are read by choosing every model once in a
scratch session. ``devin models list --format json`` adds the context windows and cost tiers (family by family).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, replace
from typing import Any

from core.provider.model import ModelInfo
from core.provider.acp.options import SessionProfile, model_entries, thought_levels
from core.provider.acp.errors import ACPError, ACPRpcError
from core.provider.acp.ordered import OrderedRpcClient
from core.provider.devin.locate import DevinCli
from core.session.side_policy import cheapness

SUPPORTS_IMAGES = "cognition.ai/supportsImages"
FUSION_PREFIX = "fusion-"

GROUPS: tuple[tuple[str, str], ...] = (
    ("claude", "Anthropic"),
    ("gpt", "OpenAI"),
    ("gemini", "Google"),
    ("grok", "xAI"),
    ("kimi", "Moonshot"),
    ("glm", "Zhipu"),
    ("deepseek", "DeepSeek"),
    ("nemotron", "NVIDIA"),
    ("swe", "Cognition"),
    ("adaptive", "Cognition"),
    ("muse", "Meta"),
)


@dataclass(frozen=True, slots=True)
class DevinModel(ModelInfo):
    display_name: str = ""
    note: str = ""
    """``Free`` for the models that cost nothing on the account."""

    @property
    def group(self) -> str:
        lowered = self.id.lower()
        return next((name for prefix, name in GROUPS if lowered.startswith(prefix)), "")


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


@dataclass(frozen=True, slots=True)
class FamilyInfo:
    window: int | None = None
    free: bool = False
    family_label: str = ""


def _trusted_family_label(
    family: Mapping[str, Any], variants: list[Mapping[str, Any]], slug: str
) -> str:
    """A CLI family name only when the listing shows it is more than one variant's label copied upward."""
    label = _text(family.get("family_label"))
    if not label:
        return ""
    distinct_label = any(
        _text(variant.get("label")).casefold() != label.casefold()
        for variant in variants
        if _text(variant.get("label"))
    )
    distinct_variant = bool(slug) and any(variant["model_uid"] != slug for variant in variants)
    return label if distinct_label or distinct_variant else ""


def cli_info(listing: Any) -> dict[str, FamilyInfo]:
    """``devin models list --format json`` -> what it knows by ``model_uid`` (and by family slug, for the variants it names
    differently from ACP)."""
    info: dict[str, FamilyInfo] = {}
    for family in (listing.get("families") if isinstance(listing, Mapping) else None) or ():
        if not isinstance(family, Mapping):
            continue
        variants = [
            variant
            for variant in family.get("variants") or ()
            if isinstance(variant, Mapping) and _text(variant.get("model_uid"))
        ]
        slug = _text(family.get("slug"))
        family_label = _trusted_family_label(family, variants, slug)
        windows = []
        tiers = []
        for variant in variants:
            window = variant.get("max_context_tokens")
            window = (
                int(window)
                if isinstance(window, (int, float)) and not isinstance(window, bool) and window > 0
                else None
            )
            free = variant.get("cost_tier") == "Free"
            info[variant["model_uid"]] = FamilyInfo(window, free, family_label)
            if window:
                windows.append(window)
            tiers.append(free)
        if slug and slug not in info and windows:
            info[slug] = FamilyInfo(min(windows), bool(tiers) and all(tiers), family_label)
    return info


def known_about(model_id: str, info: Mapping[str, FamilyInfo]) -> FamilyInfo:
    """Exactly this id, else the longest family slug it starts with."""
    found = info.get(model_id)
    if found is not None:
        return found
    best = ""
    for slug in info:
        if model_id.startswith(slug + "-") and len(slug) > len(best):
            best = slug
    return info.get(best, FamilyInfo())


def _name_key(text: str) -> str:
    return " ".join(text.casefold().split())


def _display_name(
    model_id: str, name: str, efforts: tuple[str, ...], default: str, family_label: str = ""
) -> str:
    """The model family's name when ACP repeated the default thought level as the name's last whole word."""
    if not default or default not in efforts or name == model_id:
        return name
    parts = name.rstrip().rsplit(None, 1)
    if len(parts) != 2 or parts[1].casefold() != default.casefold():
        return name
    base = parts[0].rstrip()
    if not base or family_label and _name_key(name) == _name_key(family_label):
        return name
    return base


def build_models(
    entries: Sequence[tuple[str, str, bool]],
    levels: Mapping[str, tuple[tuple[str, ...], str]],
    info: Mapping[str, FamilyInfo] | None = None,
) -> list[DevinModel]:
    models = []
    for model_id, name, images in entries:
        efforts, default = levels.get(model_id, ((), ""))
        known = known_about(model_id, info or {})
        models.append(
            DevinModel(
                id=model_id,
                display_name=_display_name(model_id, name, efforts, default, known.family_label),
                efforts=efforts,
                default_effort=default,
                supports_images=images,
                context_window=known.window,
                note="Free" if known.free else "",
            )
        )
    return models


def window_of(models: Iterable[DevinModel], model_id: str) -> int | None:
    return next((m.context_window for m in models if m.id == model_id), None)


NEW_SESSION_SECONDS = 120.0
REQUEST_SECONDS = 30.0


class DevinModels:
    def __init__(
        self,
        *,
        profile: SessionProfile,
        authorize: Callable[[], Awaitable[None]],
        connect: Callable[[], AbstractAsyncContextManager[OrderedRpcClient]],
        scratch: Callable[[], str],
        cli: DevinCli,
    ) -> None:
        self.profile = profile
        self._authorize, self._connect, self._scratch, self.cli = authorize, connect, scratch, cli
        self._models: list[DevinModel] | None = None
        self._lock = asyncio.Lock()
        self._windows: dict[str, int] = {}

    def invalidate(self, *, clear_windows: bool = False) -> None:
        self._models = None
        if clear_windows:
            self._windows.clear()

    def side_model(self, offered: Sequence[str]) -> str | None:
        """Prefer free models, then SWE-2; otherwise leave the session default alone."""
        free = [
            model
            for model in offered
            if (info := self.model_info(model)) is not None and info.note == "Free"
        ]
        pool = free or [model for model in offered if model.startswith("swe-2")]
        return min(pool, key=cheapness, default=None)

    def entries(self, options: Any) -> list[tuple[str, str, bool]]:
        return model_entries(
            options,
            self.profile.model_option,
            images_meta=SUPPORTS_IMAGES,
            excluded_prefixes=(FUSION_PREFIX,),
        )

    async def list_models(self, *, refresh: bool = False) -> list[ModelInfo]:
        """The account's models, with the thought levels each offers (cached; ``refresh`` asks again).

        They come from a scratch session (made and deleted again): its ``model`` select lists them, and choosing each one
        in turn shows that model's ``thought_level`` select (about 60 ms each)."""
        async with self._lock:
            await self._authorize()
            if self._models is None or refresh:
                async with self._connect() as client:
                    created = await client.request(
                        "session/new",
                        {"cwd": self._scratch(), "mcpServers": []},
                        timeout=NEW_SESSION_SECONDS,
                    )
                    created = created if isinstance(created, Mapping) else {}
                    session_id = str(created.get("sessionId") or "")
                    entries = self.entries(created.get("configOptions"))
                    levels: dict[str, tuple[tuple[str, ...], str]] = {}
                    try:
                        for model_id, _, _ in entries:
                            try:
                                after = await client.request(
                                    "session/set_config_option",
                                    {
                                        "sessionId": session_id,
                                        "configId": self.profile.model_option,
                                        "value": model_id,
                                    },
                                    timeout=REQUEST_SECONDS,
                                )
                            except ACPRpcError:
                                continue
                            levels[model_id] = thought_levels(
                                after.get("configOptions") if isinstance(after, Mapping) else None,
                                self.profile.thought_option,
                            )
                    finally:
                        if session_id:
                            with contextlib.suppress(ACPError):
                                await client.request(
                                    "session/delete",
                                    {"sessionId": session_id},
                                    timeout=REQUEST_SECONDS,
                                )
                    self._models = build_models(entries, levels, await self._cli_models())
            return [self._with_window(model) for model in self._models]

    async def _cli_models(self) -> dict[str, Any]:
        """Context windows and cost tiers from ``devin models list --format json`` (best effort)."""
        try:
            code, text = await self.cli.run("models", "list", "--format", "json")
            return cli_info(json.loads(text)) if code == 0 else {}
        except (ACPError, ValueError):
            return {}

    def _with_window(self, model: DevinModel) -> DevinModel:
        window = self._windows.get(model.id)
        return (
            replace(model, context_window=window) if window and not model.context_window else model
        )

    def model_info(self, model_id: str) -> DevinModel | None:
        model = next((model for model in self._models or () if model.id == model_id), None)
        return self._with_window(model) if model is not None else None

    def model_window(self, model_id: str) -> int | None:
        if not model_id:
            return None
        info = self.model_info(model_id)
        return self._windows.get(model_id) or (info.context_window if info is not None else None)

    def learn_window(self, model_id: str, window: int) -> None:
        if model_id and window > 0:
            self._windows[model_id] = window
