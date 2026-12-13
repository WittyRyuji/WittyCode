# --------------------------------------------------------------------------
# Info      :   The model list the page shows, and the translation between the page's model ids…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The model list the page shows, and the translation between the page's model ids and the engines' own.

Page ids: ChatGPT Plan's models are ``chatgpt:<id>``, Devin's ``devin:<id>``; an API provider's are
``api:<providerId>:<model entry id>``. An API provider's model is run by WittyCode's own agent loop (``core/llm``), in the
engine that also runs the ChatGPT plan's models, under the same id the page uses (``Target("wittyharness", "api:...")``).
An id of no known form (a model of an engine WittyCode no longer has) leads nowhere: ``Target("wittyharness", "")``.
Pure: no Qt.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from core.provider.sources import (
    ENGINE_PREFIXES,
    GUARDED,
    OWN_ENGINE,
    SOURCE_BY_ID,
    SOURCE_BY_ENGINE,
    runtime_engine,
    stored_engine,
    backend_for,
    SERVICE_TIER_LABELS,
    speed_model_id,
    split_speed_model,
)
from core.provider.model import ModelInfo
from core.session.state import SessionState


SPEED_PREFIX = "plan-speed:"


def speed_choice_id(model: str, speed: tuple[str, str]) -> str:
    scope, tier = speed
    return f"{SPEED_PREFIX}{scope}:{tier}:{model}"


DEVIN_PREFIX = SOURCE_BY_ID["devin"].prefix
CHATGPT_PREFIX = SOURCE_BY_ID["chatgpt"].prefix
API_PREFIX = SOURCE_BY_ID["api"].prefix


def _split_api_id(page_id: str) -> tuple[str, str] | None:
    """``api:<providerId>:<model entry id>`` -> (providerId, entry id); None for any other id or a malformed one. Entry
    ids written by older versions start with ``custom:``; a provider id typed into an old file might hold a colon, so the
    split is at the first ``:custom:`` when there is one."""
    if not page_id.startswith(API_PREFIX):
        return None
    rest = page_id[len(API_PREFIX) :]
    marker = ":custom:"
    if marker in rest:
        provider, _, tail = rest.partition(marker)
        native = "custom:" + tail
    else:
        provider, _, native = rest.partition(":")
    return (provider, native) if provider and native else None


@dataclass(frozen=True, slots=True)
class Target:
    """Where a page model id leads: which engine runs it and the id that engine knows (``""``: none does)."""

    engine: str
    model: str
    speed: tuple[str, str] | None = None


@dataclass(slots=True)
class Catalog:
    models: list[dict[str, Any]] = field(default_factory=list)
    _targets: dict[str, Target] = field(default_factory=dict)
    _page_ids: dict[tuple[str, str], str] = field(default_factory=dict)
    _speed_items: dict[str, dict[str, Any]] = field(default_factory=dict)
    _speed_available: Callable[[str, str, str], bool] | None = None

    def replace(self, snapshot: Catalog) -> None:
        """Give all consumers the same complete menu, including its account-scoped lookup tables."""
        self.models, self._targets, self._page_ids = (
            snapshot.models,
            snapshot._targets,
            snapshot._page_ids,
        )
        self._speed_items, self._speed_available = snapshot._speed_items, snapshot._speed_available

    def settings_of(self, engine: str, reported: Any) -> dict[str, str]:
        return {
            "model": self.page_id(engine, reported.model),
            "reasoning": reported.reasoning,
            "autonomy": reported.autonomy,
            "mode": reported.mode or "auto",
        }

    def binding_settings(self, session) -> dict[str, str]:
        """Execution settings, never overlaid with an unsent choice or display cache."""
        controller = session.controller
        if controller.state in (SessionState.READY, SessionState.RUNNING):
            if live := getattr(controller, "live_settings", lambda: None)():
                return self.settings_of(session.engine, live)
        return dict(session.requested)

    def cache_items(self) -> list[dict[str, Any]]:
        return [
            {
                key: stored_engine(value) if key == "engine" else value
                for key, value in item.items()
                if key != "speedChoices"
            }
            for item in self.models
        ]

    def prune_speed_choices(self) -> bool:
        stale = {key for key in self._speed_items if not self.target(key).speed}
        if not stale:
            return False
        for key in stale:
            del self._speed_items[key], self._targets[key]
        for item in self.models:
            if choices := item.get("speedChoices"):
                kept = [choice for choice in choices if choice["id"] not in stale]
                if kept:
                    item["speedChoices"] = kept
                else:
                    del item["speedChoices"]
        return True

    @classmethod
    def from_items(cls, items: Sequence[Mapping[str, Any]]) -> Catalog:
        """A list as it was cached: the target of every id follows from its prefix, the same way ``target`` reads an id
        the list does not know (an entry of an engine that is gone is left out)."""
        catalog = cls()
        for raw in items:
            item = dict(raw)
            item.pop("speedChoices", None)  # Entitlements are never restored from disk.
            target = catalog.target(item["id"])
            if not target.model:
                continue
            if backend := backend_for(item["id"]):
                item["fusionBackend"] = (
                    backend.fusion_backend
                )  # Older cached rows predate seat capability metadata.
            if "engine" in item:
                item["engine"] = runtime_engine(item["engine"])
            catalog.models.append(item)
            catalog._targets[item["id"]] = target
            catalog._page_ids[(target.engine, target.model)] = item["id"]
        return catalog

    def target(self, page_id: str) -> Target:
        """Ids the list does not know yet (it loads a moment after the start) are translated by their prefix."""
        found = self._targets.get(page_id)
        if found is not None:
            if (
                found.speed is not None
                and self._speed_available is not None
                and not self._speed_available(found.model, *found.speed)
            ):
                return Target(OWN_ENGINE, "")
            return found
        if split_speed_model(page_id):
            return Target(
                OWN_ENGINE, ""
            )  # A saved option is not an entitlement or a native model id.
        for engine, prefix in ENGINE_PREFIXES.items():
            if page_id.startswith(prefix):
                return Target(engine, page_id[len(prefix) :])
        if _split_api_id(page_id) is not None:
            return Target(OWN_ENGINE, page_id)
        return Target(OWN_ENGINE, "")

    def page_id(self, engine: str, model: str) -> str:
        engine = runtime_engine(engine)
        found = self._page_ids.get((engine, model))
        if found is not None:
            return found
        if model.startswith(API_PREFIX) or (
            engine == OWN_ENGINE and model.startswith((CHATGPT_PREFIX, *GUARDED))
        ):
            return model
        return ENGINE_PREFIXES.get(engine, "") + model

    def find(self, page_id: str) -> dict[str, Any] | None:
        if page_id in self._speed_items:
            return self._speed_items[page_id] if self.target(page_id).speed else None
        return next((m for m in self.models if m["id"] == page_id), None)

    def source_of(self, page_id: str) -> str:
        found = self.find(page_id)
        if found is not None:
            return found["source"]
        for engine, prefix in ENGINE_PREFIXES.items():
            if page_id.startswith(prefix):
                return SOURCE_BY_ENGINE[engine].id
        parsed = _split_api_id(page_id)
        return f"{API_PREFIX}{parsed[0]}" if parsed is not None else ""

    def engine_of(self, page_id: str) -> str:
        return self.target(page_id).engine


def _text(value: Any) -> str:
    return str(getattr(value, "value", value) or "")


def _efforts(values: Iterable[Any] | None) -> list[str]:
    return [_text(v) for v in values or ()]


def build_catalog(
    *,
    factory_models: Sequence[Any] = (),
    devin_models: Sequence[Any] = (),
    antigravity_models: Sequence[Any] = (),
    chatgpt_models: Sequence[Any] = (),
    speed_scope: str = "",
    speed_available: Callable[[str, str, str], bool] | None = None,
    api_models: Sequence[Any] = (),
    grok_models: Sequence[ModelInfo] = (),
) -> Catalog:
    """Project native descriptors into the page menu. API specs already carry their provider and window."""
    catalog = Catalog(_speed_available=speed_available)

    def add(item: dict[str, Any], target: Target, native: str) -> None:
        if backend := backend_for(item["id"]):
            item["fusionBackend"] = backend.fusion_backend
        catalog.models.append(item)
        catalog._targets[item["id"]] = target
        catalog._page_ids[(target.engine, native)] = item["id"]

    for model in factory_models:
        native = model["id"]
        item = {
            "id": "factory:" + native,
            "label": model.get("displayName") or native,
            "source": "factory",
            "efforts": model.get("supportedReasoningEfforts") or [],
            "defaultEffort": model.get("defaultReasoningEffort") or "",
            "window": model.get("contextWindow") or 0,
        }
        if model.get("noImageSupport"):
            item["noImages"] = True
        add(item, Target("factory", native), native)

    for model in devin_models:
        item = {
            "id": DEVIN_PREFIX + model.id,
            "label": model.display_name or model.id,
            "source": "devin",
            "efforts": list(model.efforts),
            "defaultEffort": model.default_effort or "",
            "window": model.context_window or 0,
        }
        if model.group:
            item["group"] = model.group
        if model.note:
            item["note"] = model.note
        if not model.supports_images:
            item["noImages"] = True
        add(item, Target("devin", model.id), model.id)

    source = SOURCE_BY_ID["antigravity"]
    for model in antigravity_models:
        item = {
            "id": source.prefix + model.id,
            "label": model.display_name or model.id,
            "source": source.id,
            "efforts": list(model.efforts),
            "defaultEffort": model.default_effort,
            "window": model.context_window or 0,
        }
        if not model.supports_images:
            item["noImages"] = True
        add(item, Target(source.engine, model.id), model.id)

    for model in chatgpt_models:
        item = {
            "id": CHATGPT_PREFIX + model.id,
            "label": model.display_name or model.id,
            "source": "chatgpt",
            "efforts": list(model.efforts),
            "defaultEffort": model.default_effort or "",
            "window": model.context_window or 0,
        }
        if not model.supports_images:
            item["noImages"] = True
        add(item, Target(OWN_ENGINE, model.id), model.id)
        if speed_scope and not model.id.startswith((API_PREFIX, *GUARDED)):
            for tier in getattr(model, "service_tiers", ()):
                label = SERVICE_TIER_LABELS.get(tier)
                if not label or (
                    speed_available is not None and not speed_available(model.id, speed_scope, tier)
                ):
                    continue
                speed = (speed_scope, tier)
                key = speed_choice_id(model.id, speed)
                saved_id = speed_model_id(model.id, tier)
                if split_speed_model(saved_id) is None:
                    continue
                item.setdefault("speedChoices", []).append(
                    {"id": key, "modelId": saved_id, "label": label}
                )
                for option in (key, saved_id):
                    catalog._targets[option] = Target(OWN_ENGINE, model.id, speed)
                    catalog._speed_items[option] = {
                        **item,
                        "id": option,
                        "label": f"{item['label']} {label}",
                    }
                    del catalog._speed_items[option]["speedChoices"]
                catalog._speed_items[key].pop(
                    "fusionBackend", None
                )  # Session picks cannot be saved as Fusion seats.

    for spec in api_models:
        item = {
            "id": spec.id,
            "label": spec.display,
            "source": f"{API_PREFIX}{spec.provider_id}",
            "engine": OWN_ENGINE,
            "efforts": list(spec.efforts),
            "defaultEffort": spec.reasoning,
            "window": spec.window or 0,
        }
        if not spec.images:
            item["noImages"] = True
        add(item, Target(OWN_ENGINE, spec.id), spec.id)
    for model in grok_models:
        item = {
            "id": model.id,
            "label": model.display_name,
            "source": SOURCE_BY_ID["grok"].prefix.removesuffix(":"),
            "engine": OWN_ENGINE,
            "efforts": list(model.efforts),
            "defaultEffort": model.default_effort,
            "window": model.context_window or 0,
        }
        if not model.supports_images:
            item["noImages"] = True
        add(item, Target(OWN_ENGINE, model.id), model.id)
    return catalog


def settings_for_model(
    catalog: Catalog, current: Mapping[str, str], page_id: str
) -> tuple[dict[str, str], list[str]]:
    """What a session's settings become when its model changes: a reasoning level the new model does not offer is
    replaced by its own default; the permission scale belongs to the engine. Returns (settings, names that changed)."""
    settings = {**current, "model": page_id}
    changed: list[str] = []
    model = catalog.find(page_id)
    if model is None:
        return settings, changed
    efforts = model["efforts"]
    if efforts and settings.get("reasoning") not in efforts:
        settings["reasoning"] = model["defaultEffort"] or efforts[0]
        changed.append("reasoning")
    elif not efforts and settings.get("reasoning"):
        settings["reasoning"] = ""
        changed.append("reasoning")
    return settings, changed
