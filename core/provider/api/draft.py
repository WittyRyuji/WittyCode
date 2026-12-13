# --------------------------------------------------------------------------
# Info      :   Validate a provider edit and build its persisted model entries.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import copy
import json
import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from core.provider.api.models import (
    _HEADER_NAME,
    _NO_KEY,
    BEDROCK,
    BEDROCK_METHODS,
    EFFORTS,
    KINDS,
    ProviderError,
    _entry_key,
    _env_names,
    _Key,
    _key_index,
    _norm_url,
    _positive_int,
    _protected_header_conflict,
    _reasoning_args,
    _text,
)
from core.provider.api.keys import (
    PROTECTED_KEY_FIELD,
    PROTECTED_KEYS_FIELD,
    ProviderSecretError,
    pack_keys,
    validate_key,
)


@dataclass
class _Row:
    id: str
    display_name: str
    context: int | None
    max_output: int | None
    reasoning: str
    images: bool
    selected_key_index: int = 0


@dataclass
class _KeyEdit:
    name: str
    key: str = field(repr=False)
    stored_index: int | None


@dataclass
class _Draft:
    id: str
    name: str
    kind: str
    base_url: str
    key_mode: str
    key_hint: str
    bearer: bool
    bedrock: dict[str, str] | None
    headers: list[tuple[str, str]]
    extra_args: dict[str, Any]
    reasoning_args: dict[str, dict[str, Any]] | None
    models: list[_Row]
    key_edits: tuple[_KeyEdit, ...] = field(default=(), repr=False)

    def header_conflict(self) -> str:
        return (
            _protected_header_conflict(name for name, _ in self.headers)
            if self.key_mode == "protected"
            else ""
        )

    @property
    def key(self) -> tuple[str, str]:
        if self.kind == BEDROCK:
            return (BEDROCK, (self.bedrock or {}).get("region", ""))
        return (self.kind, _norm_url(self.base_url))


def _optional_count(value: Any, reason: str) -> int | None:
    if value is None or value == "":
        return None
    number = _positive_int(value)
    if number is None:
        raise ProviderError(reason)
    return number


def _parse_key_edits(draft: Mapping) -> tuple[_KeyEdit, ...]:
    def parse_key(value: Any) -> str:
        if not isinstance(value, str):
            raise ProviderError("api.key.type")
        value = value.strip(" \t")
        if value:
            try:
                validate_key(value)
            except ProviderSecretError as error:
                raise ProviderError(error.reason) from None
        return value

    if "newApiKeys" not in draft:
        key = parse_key(draft.get("newApiKey", ""))
        return (_KeyEdit("", key, None),) if key else ()
    edits = draft["newApiKeys"]
    if not isinstance(edits, list) or not edits:
        raise ProviderError("api.key.minimum")
    parsed = []
    for row in edits:
        if not isinstance(row, Mapping):
            raise ProviderError("api.key.list")
        key = parse_key(row.get("key", ""))
        index = row.get("storedIndex")
        if not key and index is None:
            raise ProviderError("api.key.blank")
        parsed.append(_KeyEdit(_text(row.get("name")), key, index if not key else None))
    return tuple(parsed)


def _parse_draft(draft: Any, *, connection_only: bool = False) -> _Draft:
    """Validate a ProviderDraft the way the editor does. ``connection_only`` skips what a connection test does not need."""
    if not isinstance(draft, Mapping):
        raise ProviderError("api.draft.invalid")
    kind = draft.get("kind")
    if kind not in KINDS:
        raise ProviderError("api.draft.protocol")
    name = _text(draft.get("name"))
    if not connection_only and not name:
        raise ProviderError("api.draft.name")

    base_url = ""
    if kind != BEDROCK:
        base_url = _text(draft.get("baseUrl"))
        if not base_url:
            raise ProviderError("api.url.empty")
        try:
            parts = urlsplit(base_url)
            valid = bool(re.match(r"^https?://\S+$", base_url) and parts.hostname)
        except ValueError:
            valid = False
        if not valid:
            raise ProviderError("api.url.scheme")
        if parts.username is not None or parts.password is not None:
            raise ProviderError("api.url.credentials")

    key_mode, key_hint = "none", ""
    key_edits: tuple[_KeyEdit, ...] = ()
    if kind != BEDROCK:
        key_mode = draft.get("keyMode")
        if key_mode not in ("env", "none", "inline", "protected"):
            raise ProviderError("api.key.source")
        key_hint = _text(draft.get("keyHint")) if key_mode in ("env", "inline") else ""
        if key_mode == "protected":
            key_edits = _parse_key_edits(draft)
        elif draft.get("newApiKey") or draft.get("newApiKeys"):
            raise ProviderError("api.key.mode")
        if key_mode == "env":
            names = _env_names(key_hint)
            if not names:
                raise ProviderError("api.key.variables", example="${KEY1},${KEY2}")
            key_hint = ",".join("${" + name + "}" for name in names)
    bearer = bool(draft.get("bearer")) and kind == "anthropic" and key_mode != "none"

    bedrock: dict[str, str] | None = None
    if kind == BEDROCK:
        raw = draft.get("bedrock") if isinstance(draft.get("bedrock"), Mapping) else {}
        method = raw.get("method") or "aws-credentials"
        if method not in BEDROCK_METHODS:
            raise ProviderError("api.bedrock.source")
        bedrock = {
            "method": method,
            "region": _text(raw.get("region")),
            "profile": _text(raw.get("profile")),
        }

    headers: list[tuple[str, str]] = []
    seen_headers: set[str] = set()
    for item in draft.get("headers") or []:
        if not isinstance(item, Mapping):
            continue
        header, value = _text(item.get("k")), item.get("v")
        value = value if isinstance(value, str) else ""
        if not header:
            if value.strip():
                raise ProviderError("api.header.empty")
            continue
        if not _HEADER_NAME.match(header):
            raise ProviderError("api.header.name")
        if "\r" in value or "\n" in value:
            raise ProviderError("api.header.newline", header=header)
        if header.lower() in seen_headers:
            raise ProviderError("api.header.duplicate", header=header)
        seen_headers.add(header.lower())
        headers.append((header, value))

    extra_args: dict[str, Any] = {}
    reasoning_args = (
        None  # Absent in older clients, or mixed entries: preserve their individual mappings.
    )
    models: list[_Row] = []
    if not connection_only:
        if "reasoningArgs" in draft:
            text = draft["reasoningArgs"]
            if not isinstance(text, str):
                raise ProviderError("api.reasoning.text")
            try:
                parsed = json.loads(text) if text.strip() else {}
            except ValueError:
                raise ProviderError("api.reasoning.json") from None
            reasoning_args = _reasoning_args(parsed)
            if kind == BEDROCK and reasoning_args:
                raise ProviderError("api.reasoning.bedrock")
        text = draft.get("extraArgs")
        if isinstance(text, str) and text.strip():
            try:
                parsed = json.loads(text)
            except ValueError:
                raise ProviderError("api.extra.json") from None
            if not isinstance(parsed, dict):
                raise ProviderError("api.extra.object")
            extra_args = parsed
        seen: set[str] = set()
        for item in draft.get("models") or []:
            if not isinstance(item, Mapping):
                continue
            model_id = _text(item.get("id"))
            if not model_id:
                continue
            if model_id in seen:
                raise ProviderError("api.model.duplicate", model=model_id)
            seen.add(model_id)
            reasoning = item.get("reasoning") or ""
            if reasoning not in ("", *EFFORTS):
                raise ProviderError("api.model.effort")
            selected_key_index = item.get("selectedKeyIndex", 0)
            models.append(
                _Row(
                    id=model_id,
                    display_name=_text(item.get("displayName")),
                    context=_optional_count(item.get("contextWindow"), "api.model.context"),
                    max_output=_optional_count(item.get("maxOutput"), "api.model.output"),
                    reasoning=reasoning,
                    images=bool(item.get("images")),
                    selected_key_index=selected_key_index,
                )
            )
        if not models:
            raise ProviderError("api.model.required")

    return _Draft(
        id=_text(draft.get("id")) or "p" + uuid.uuid4().hex[:10],
        name=name,
        kind=kind,
        base_url=base_url,
        key_mode=key_mode,
        key_hint=key_hint,
        key_edits=key_edits,
        bearer=bearer,
        bedrock=bedrock,
        headers=headers,
        extra_args=extra_args,
        reasoning_args=reasoning_args,
        models=models,
    )


def _set_or_drop(entry: dict, name: str, value: Any) -> None:
    if value is None:
        entry.pop(name, None)
    else:
        entry[name] = value


def _build_entry(
    existing: dict | None, draft: _Draft, row: _Row, headers: dict[str, str], credential: _Key
) -> dict:
    """One customModels entry for a model row. Fields the editor does not own are kept from ``existing``."""
    entry = copy.deepcopy(existing) if existing is not None else {}
    entry["model"] = row.id
    if row.display_name:
        entry["displayName"] = row.display_name
    elif existing is None or "displayName" in entry:
        entry["displayName"] = row.id
    is_bedrock = draft.kind == BEDROCK
    own = _entry_key(entry) if draft.key_mode == "inline" else _NO_KEY
    for name in (
        PROTECTED_KEY_FIELD,
        PROTECTED_KEYS_FIELD,
        "apiKeyHelper",
        "apiKeyHelperTtlMs",
        "selectedKeyIndex",
    ):
        entry.pop(name, None)
    if is_bedrock:
        entry.pop("baseUrl", None)
    else:
        entry["baseUrl"] = draft.base_url
    key_count = 0
    if draft.key_mode == "env":
        entry["apiKey"] = draft.key_hint
        key_count = len(_env_names(draft.key_hint))
    elif draft.key_mode == "inline":
        entry["apiKey"] = own.secret if own.mode == "inline" else credential.secret
    else:
        entry.pop("apiKey", None)
        if draft.key_mode == "protected":
            key_count = len(credential.protected)
            if key_count == 1 and not credential.protected[0][0]:
                entry[PROTECTED_KEY_FIELD] = credential.protected[0][1]
            else:
                entry[PROTECTED_KEYS_FIELD] = pack_keys(credential.protected)
    if key_count and (index := _key_index(row.selected_key_index, key_count)):
        entry["selectedKeyIndex"] = index
    if draft.bearer:
        entry["authMode"] = "bearer"
    elif entry.get("authMode") == "bearer":
        del entry["authMode"]
    if is_bedrock:
        previous = (
            existing.get("provider")
            if existing is not None and isinstance(existing.get("bedrock"), dict)
            else None
        )
        entry["provider"] = previous if previous in ("anthropic", "openai", BEDROCK) else BEDROCK
    else:
        entry["provider"] = draft.kind
    _set_or_drop(entry, "maxOutputTokens", row.max_output)
    _set_or_drop(entry, "maxContextLimit", row.context)
    if row.reasoning:
        entry["reasoningEffort"] = row.reasoning
    elif not (
        isinstance(entry.get("reasoningEffort"), str) and entry["reasoningEffort"] not in EFFORTS
    ):
        entry.pop("reasoningEffort", None)
    default_no_images = entry["provider"] == "generic-chat-completion-api"
    if existing is None or "noImageSupport" in entry or (not row.images) != default_no_images:
        entry["noImageSupport"] = not row.images
    _set_or_drop(entry, "extraHeaders", dict(headers) or None)
    _set_or_drop(entry, "extraArgs", dict(draft.extra_args) or None)
    if draft.reasoning_args is not None and not is_bedrock:
        _set_or_drop(entry, "reasoningArgs", copy.deepcopy(draft.reasoning_args) or None)
    if is_bedrock and draft.bedrock is not None:
        block = copy.deepcopy(entry["bedrock"]) if isinstance(entry.get("bedrock"), dict) else {}
        implied = (
            "authMethod" not in block
            and entry.get("bedrock") is not None
            and draft.bedrock["method"] == "aws-credentials"
        )
        if not implied:
            block["authMethod"] = draft.bedrock["method"]
        _set_or_drop(block, "awsRegion", draft.bedrock["region"] or None)
        _set_or_drop(block, "awsProfile", draft.bedrock["profile"] or None)
        if block.get("authMethod") == "credentials-command" and not _text(
            block.get("awsCredentialExport")
        ):
            raise ProviderError("api.bedrock.command")
        entry["bedrock"] = block
    else:
        entry.pop("bedrock", None)
    return entry
