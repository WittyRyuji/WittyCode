# --------------------------------------------------------------------------
# Info      :   API providers: the ``customModels`` list of WittyCode's own models file…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""API providers: the ``customModels`` list of WittyCode's own models file (``models.json``), as the settings page shows it.

The page talks to ``ApiAccount`` through the bridge; every value that crosses is JSON-shaped
with the camelCase keys of ``desktop/frontend/types.ts`` (``ApiProvider``, ``ProviderDraft``, ``ApiModel``) and no returned
value ever holds a secret (a legacy plaintext key is only visible as a masked tail).

What the models file holds (``models.json`` -> ``customModels``, an array of objects)
------------------------------------------------------------------------------------
The common "bring your own key" format of agent applications. WittyCode reads and writes only its own file, next to its
settings; it never reads another program's settings.

Fields of one entry (``model`` is the only one that is always there):

- ``model`` (str): the id sent to the API. ``displayName`` (str): the name in the model menu; ``model`` when it is
  missing. ``baseUrl`` (str, http/https): required unless the entry has a ``bedrock`` block.
- ``provider``: exactly ``anthropic`` | ``openai`` | ``generic-chat-completion-api`` | ``bedrock-converse``.
  ``bedrock-converse`` requires a ``bedrock`` block; a ``bedrock`` block also goes with ``anthropic`` (InvokeModel /
  Messages) and ``openai`` (Bedrock's OpenAI endpoint), never with ``generic-chat-completion-api``.
- ``apiKey`` (str, optional, never empty): ``${VAR_NAME}`` is expanded from the environment (also in ``extraHeaders``
  values and in ``bedrock.awsRegion`` / ``awsProfile`` / ``bedrockBaseUrl`` / ``requestMetadata``); an unset variable is
  an error naming it. The literal placeholders ``YOUR_API_KEY`` and ``YOUR_OPENAI_API_KEY`` make the entry unusable.
  Separate multiple references with commas. Omit it for keyless endpoints.
- ``wittycodeProtectedApiKey``: an opaque Windows current-user DPAPI value, bound to the interface kind and Base URL.
  Named or multiple directly entered keys use ``wittycodeProtectedKeys`` (a JSON string of name/ciphertext records) instead.
- ``selectedKeyIndex`` (int, optional): which key this model uses, zero-based; omitted means the first key.
  Legacy ``apiKeyHelper`` / ``apiKeyHelperTtlMs`` fields are ignored and removed when the entry is saved.
- ``authMode``: ``bearer`` (send ``Authorization: Bearer`` instead of ``x-api-key``; only valid with
  ``provider: anthropic`` and no ``bedrock``) or ``provider-default``.
- ``maxOutputTokens``, ``maxContextLimit`` (positive ints), ``reasoningEffort`` (the default level; it also makes the
  menu offer off/minimal/low/medium/high/xhigh/max), ``noImageSupport`` (bool; the default is true for ``generic-chat-completion-api`` and
  false for the other three), ``enableThinking`` / ``thinkingMaxTokens`` (anthropic and bedrock only), ``baseModelId`` /
  ``useInRouter`` (kept as they are), ``extraHeaders`` (object of str; names unique ignoring case), ``extraArgs``
  (object, merged into the request body last), ``reasoningArgs`` (effort -> top-level body fragment, applied before
  ``extraArgs``; a null field removes it). The advanced editor shares a mapping across a provider's models; distinct existing
  per-entry mappings are preserved unless explicitly replaced.
- ``bedrock`` (object): ``authMethod`` (``aws-credentials`` | ``credentials-command`` | ``environment-api-key``;
  ``credentials-command`` needs ``awsCredentialExport``), ``awsRegion``, ``awsProfile``, ``bedrockBaseUrl``,
  ``awsAuthRefresh``, ``awsCredentialExport``, ``requestMetadata``.
- ``id`` (str) and ``index`` (number): optional; WittyCode never writes them and keeps them on entries that have them.

Entries that cannot be used (no ``model``, an unknown ``provider``, neither ``baseUrl`` nor ``bedrock``, a placeholder
key, a broken combination above) are skipped; they are left in the file untouched.

The id of a model
-----------------
``custom:<name>-<n>`` where ``name`` is ``displayName`` (``model`` when there is none) trimmed with every run of
whitespace replaced by one ``-``, and ``n`` is how many *earlier usable entries* have the same ``name`` (0 for the first).
So with distinct display names every id ends in ``-0`` and deleting an entry in the middle changes no other id; only the
later ones of a group of identical names move up. Two older forms are still understood by ``provider_of`` (``n`` = the
0-based position in the array, and ``custom:<model>``), so conversations saved with them keep their model. The rule is in
``custom_model_id``. The page's id is ``api:<provider id>:custom:<name>-<n>``.

How WittyCode keeps its own layer
---------------------------------
``customModels`` is flat. Entries are grouped into providers by ``(provider kind, baseUrl)`` (Bedrock: kind + region).
A sidecar JSON (``providers.json`` next to WittyCode's settings: ``{"version": 1, "providers": [{"id", "name", "kind",
"baseUrl"}]}``, Bedrock records also carry ``region``) remembers only the id and the display name of a group; a group
without a record is an "auto" provider named after its host with an id derived from the key, so it is stable. Only
``customModels`` is ever written to settings.json (read-modify-write, other keys and unknown entry fields kept; the first
write makes one ``settings.json.wittycode-backup``); a group's entries are replaced in place when it already exists.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any

from core.provider.common.aws_sigv4 import BEARER_VARIABLE, AwsError, BedrockSettings, Resolver
from core.provider.common.http import StreamGroup
from core.provider.contracts import AccountEvents
from core.provider.api import is_api_model
from core.provider.sources import SOURCES
from core.provider.api.discovery import (
    BEDROCK_TEST_NOTE,
    _fail,
    _NoRedirect,
    discover_models,
)
from core.provider.api.draft import (
    _build_entry,
    _Draft,
    _parse_draft,
)
from core.provider.api.models import (
    _ENV_ANY,
    _NO_KEY,
    BEDROCK,
    DEFAULT_THINKING,
    EFFORTS,
    ApiModels,
    ApiModelSpec,
    BedrockPlan,
    ProviderError,
    _bedrock_settings,
    _build_groups,
    _check_metadata,
    _custom_ids,
    _display_of,
    _entry_key,
    _env_names,
    _Group,
    _group_key_info,
    _Key,
    _key_index,
    _open_key,
    _positive_int,
    _protected_header_conflict,
    _provider_view,
    _reasoning_args,
    _record_key,
    _resolve_headers,
    _text,
    _valid_record,
)
from core.provider.api.environment import (
    _lookup,
    _registry_environment,
)
from core.provider.api.keys import (
    PROTECTED_KEY_FIELD,
    PROTECTED_KEYS_FIELD,
    ProviderSecretError,
    endpoint,
    seal,
)
from core.provider.api.models import known_window

log = logging.getLogger(__name__)

MODELS_FILE_ENV = "WITTYCODE_MODELS_FILE"
"""A models file of its own (tests, a second profile) instead of ``%APPDATA%\\WittyCode\\models.json``."""
MODELS_FILE = "models.json"
"""WittyCode's own file of the API providers' model entries: ``{"customModels": [...]}`` in the format described above."""


BACKUP_SUFFIX = ".wittycode-backup"

AWS_COMMAND_TIMEOUT = 20.0
AWS_LOGIN_TIMEOUT = 180.0
"""A login command waits for the user in a browser."""

CREATE_NO_WINDOW = 0x08000000


@dataclass
class _State:
    doc: dict
    entries: list
    records: list[dict]
    groups: list[_Group]


class ApiAccount(AccountEvents):
    def __init__(
        self,
        models_file: Path | None = None,
        sidecar: Path | None = None,
        environ: Mapping[str, str] | None = None,
        registry_env: Callable[[], Mapping[str, str]] | None = None,
        *,
        profile_root: Path | None = None,
        opener: Callable[..., Any] | None = None,
        aws_home: Path | None = None,
    ) -> None:
        self._environ: Mapping[str, str] = os.environ if environ is None else environ
        if profile_root is None:
            supplied = models_file if models_file is not None else sidecar
            if supplied is None:
                raise ValueError("ApiAccount needs a profile root or an explicit store path")
            profile_root = Path(supplied).parent
        if models_file is None:
            override = _text(self._environ.get(MODELS_FILE_ENV))
            models_file = Path(override).expanduser() if override else profile_root / MODELS_FILE
        self.models_file = Path(models_file)
        self.sidecar = Path(sidecar) if sidecar is not None else profile_root / "providers.json"
        self._registry_env = registry_env or _registry_environment
        self._opener = opener or urllib.request.build_opener(_NoRedirect()).open
        super().__init__()
        self._lock = threading.RLock()
        self._aws_home = aws_home
        self._aws = self._resolver()
        self.streams = StreamGroup()
        self.directory = ApiModels(
            self,
            excluded_prefixes=tuple(
                s.prefix for s in SOURCES if is_api_model(s.prefix) and s.billing != "api"
            ),
        )

    def _resolver(self) -> Resolver:
        return Resolver(
            self._variable_or_none,
            lambda command: self._run_aws_command(command, AWS_COMMAND_TIMEOUT, "AWS 凭据命令"),
            lambda command: self._run_aws_command(
                command, AWS_LOGIN_TIMEOUT, "awsAuthRefresh 命令", need_output=False
            ),
            home=self._aws_home,
        )

    def snapshot(self) -> dict[str, Any]:
        return {"auth": "external", "externallyManaged": True}

    async def sign_out(self, account_id: str | None = None) -> dict[str, Any]:
        self.streams.disconnect()
        self.streams = StreamGroup()
        self.directory.invalidate()
        self._aws = self._resolver()
        return self._publish(self.snapshot())

    def _run_aws_command(
        self, command: str, timeout: float, what: str, *, need_output: bool = True
    ) -> str:
        """Run an AWS command and return trimmed stdout."""
        options: dict[str, Any] = {}
        if os.name == "nt":
            options["creationflags"] = CREATE_NO_WINDOW
        try:
            process = subprocess.Popen(
                command,
                shell=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                errors="replace",
                cwd=str(Path.home()),
                **options,
            )
        except OSError:
            raise ProviderError(f"{what}没法运行。") from None
        try:
            stdout, _ = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            if os.name == "nt":
                try:
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(process.pid)],
                        capture_output=True,
                        timeout=5,
                        creationflags=CREATE_NO_WINDOW,
                    )
                except (OSError, subprocess.SubprocessError):
                    process.kill()
            else:
                process.kill()
            try:
                process.communicate(timeout=2)
            except subprocess.SubprocessError:
                pass
            raise ProviderError(f"{what} {int(timeout)} 秒内没有返回。") from None
        if process.returncode != 0:
            raise ProviderError(f"{what}失败了（退出码 {process.returncode}）。")
        key = (stdout or "").strip()
        if not key and need_output:
            raise ProviderError(f"{what}没有输出内容。")
        return key

    # ------------------------------------------------------------------------------------------------ public reads

    def list(self) -> list[dict]:
        with self._lock:
            state = self._load()
            return [_provider_view(g, state.entries) for g in state.groups]

    def env_status(self, names: Sequence[str]) -> dict[str, str]:
        registry: Mapping[str, str] | None = None
        out: dict[str, str] = {}
        for name in names:
            if not isinstance(name, str) or not name:
                continue
            if _lookup(self._environ, name):
                out[name] = "set"
                continue
            if registry is None:
                registry = self._registry()
            out[name] = "pending" if _lookup(registry, name) else "unset"
        return out

    def custom_model_ids(self, provider_id: str) -> list[tuple[str, str]]:
        """[(the model's custom id, model id sent to the API)] for the provider's entries, in file order.

        Empty when the provider is unknown or settings.json cannot be read (``list`` is where that error is reported).
        """
        with self._lock:
            try:
                state = self._load()
            except ProviderError:
                return []
            group = next((g for g in state.groups if g.id == provider_id), None)
            if group is None:
                return []
            members = set(group.indices)
            return [
                (cid, state.entries[i]["model"].strip())
                for i, cid, _legacy in _custom_ids(state.entries)
                if i in members
            ]

    @staticmethod
    def _entry_of(state: Any, custom_model_id: str, display_name: str = "") -> int | None:
        """The index in ``customModels`` of the entry a custom model id names (current id, the older position-based id,
        ``custom:<model>``, and last the display name when it is unique); None when it is none of ours."""
        ids = _custom_ids(state.entries)
        for index, current, _legacy in ids:
            if current == custom_model_id:
                return index
        for index, _current, legacy in ids:
            if legacy == custom_model_id:
                return index
        if custom_model_id.startswith("custom:"):
            model = custom_model_id[len("custom:") :]
            for index, _current, _legacy in ids:
                if state.entries[index]["model"].strip() == model:
                    return index
        if display_name:
            named = [
                i for i, _current, _legacy in ids if _display_of(state.entries[i]) == display_name
            ]
            if len(named) == 1:
                return named[0]
        return None

    def provider_of(self, custom_model_id: str, display_name: str = "") -> str | None:
        """The id of the provider that owns a custom model id; None when the model is not one of ours (or the file is unreadable)."""
        with self._lock:
            try:
                state = self._load()
            except ProviderError:
                return None
            index = self._entry_of(state, custom_model_id, display_name)
            if index is None:
                return None
            return {i: g.id for g in state.groups for i in g.indices}.get(index)

    def limits_of(
        self, custom_model_id: str, display_name: str = ""
    ) -> tuple[int | None, int | None]:
        """``(context window, largest answer)`` from the entry; a missing window falls back to an exact documented model id.
        Each is None when neither is known (or the model is not ours)."""
        with self._lock:
            try:
                state = self._load()
            except ProviderError:
                return None, None
            index = self._entry_of(state, custom_model_id, display_name)
            if index is None:
                return None, None
            entry = state.entries[index]
            return _positive_int(entry.get("maxContextLimit")) or known_window(
                entry["model"]
            ), _positive_int(entry.get("maxOutputTokens"))

    def window_of(self, custom_model_id: str, display_name: str = "") -> int | None:
        """The configured window, or the exact model's documented window; None when neither is known (or it is not ours)."""
        return self.limits_of(custom_model_id, display_name)[0]

    # ------------------------------------------------------------------------------- the models WittyCode runs itself

    def api_models(self) -> list[ApiModelSpec]:
        """The models of the API providers that WittyCode's own agent loop runs (every kind, Bedrock's too), in file order. Empty when
        settings.json cannot be read (``list`` is where that error is reported)."""
        with self._lock:
            try:
                state = self._load()
            except ProviderError:
                return []
            owner = {i: g for g in state.groups for i in g.indices}
            specs: list[ApiModelSpec] = []
            for index, custom_id, _legacy in _custom_ids(state.entries):
                group = owner.get(index)
                entry = state.entries[index]
                if group is None:
                    continue
                reasoning = entry.get("reasoningEffort")
                headers = entry.get("extraHeaders")
                extra = entry.get("extraArgs")
                specs.append(
                    ApiModelSpec(
                        id=f"api:{group.id}:{custom_id}",
                        native=entry["model"].strip(),
                        display=_display_of(entry),
                        provider_id=group.id,
                        provider_name=group.name,
                        kind=entry["provider"],
                        base_url=_text(entry.get("baseUrl")),
                        window=_positive_int(entry.get("maxContextLimit"))
                        or known_window(entry["model"]),
                        max_output=_positive_int(entry.get("maxOutputTokens")),
                        reasoning=reasoning if reasoning in EFFORTS else "",
                        images=not (
                            entry["noImageSupport"]
                            if isinstance(entry.get("noImageSupport"), bool)
                            else entry["provider"] == "generic-chat-completion-api"
                        ),
                        bearer=entry.get("authMode") == "bearer",
                        headers=tuple(
                            (str(k), str(v)) for k, v in headers.items() if isinstance(v, str)
                        )
                        if isinstance(headers, dict)
                        else (),
                        extra_args=dict(extra) if isinstance(extra, dict) else {},
                        reasoning_args=_reasoning_args(entry.get("reasoningArgs", {}))
                        if group.kind != BEDROCK
                        else {},
                        key=_entry_key(entry),
                        selected_key_index=entry.get("selectedKeyIndex", 0),
                        bedrock=_bedrock_settings(entry.get("bedrock")),
                        thinking=(_positive_int(entry.get("thinkingMaxTokens")) or DEFAULT_THINKING)
                        if entry.get("enableThinking") is True
                        and entry["provider"] in ("anthropic", BEDROCK)
                        else None,
                    )
                )
            return specs

    def api_model(self, model_id: str) -> ApiModelSpec | None:
        return next((spec for spec in self.api_models() if spec.id == model_id), None)

    def api_stamp(self) -> tuple[int, int]:
        """Changes whenever the files the models come from do (their modification times): a cache of ``api_models`` is good while it holds."""

        def stamp(path: Path) -> int:
            try:
                return path.stat().st_mtime_ns
            except OSError:
                return 0

        return stamp(self.models_file), stamp(self.sidecar)

    def api_key(self, spec: ApiModelSpec) -> str | None:
        """The key for a request to this model, read now: from the environment or the user's registry variables (so one set after
        WittyCode started works at once, there being no process that needs a restart), or decrypted from the model entry for this endpoint. ``None``: no key is needed."""
        key = spec.key
        if key.mode == "protected":
            if conflict := _protected_header_conflict(name for name, _ in spec.headers):
                raise ProviderError(conflict, reason="api.setup.header")
            blob = (
                key.protected[_key_index(spec.selected_key_index, len(key.protected))][1]
                if key.protected
                else None
            )
            return _open_key(blob, spec.kind, spec.base_url)
        if key.mode == "env":
            return self._variable(
                key.env_names[_key_index(spec.selected_key_index, len(key.env_names))]
            )
        if key.mode == "inline":
            return key.secret
        return None

    def bedrock_plan(self, spec: ApiModelSpec) -> BedrockPlan:
        """Where and how a request to a Bedrock model goes, with everything looked up now: the region, the endpoint, the credentials
        (read from the environment, files, a command or the SSO cache; kept until they near their end) and the request metadata.
        Raises ``ProviderError`` with a sentence for the user."""
        raw = spec.bedrock
        if raw is None:
            raise ProviderError("这不是 Bedrock 的模型。")

        def expand(text: str) -> str:
            return _ENV_ANY.sub(lambda m: self._variable(m.group(1)), text)

        sends_tags = spec.kind in (BEDROCK, "anthropic")
        metadata = tuple((expand(k), expand(v)) for k, v in raw.metadata) if sends_tags else ()
        _check_metadata(metadata)
        settings = BedrockSettings(
            method=raw.method,
            region=expand(raw.region),
            profile=expand(raw.profile),
            base_url=expand(raw.base_url),
            auth_refresh=raw.auth_refresh,
            credential_export=raw.credential_export,
            metadata=metadata,
        )
        resolver = self._aws
        try:
            region = resolver.region(settings)
        except AwsError as error:
            raise ProviderError(str(error), reason="api.setup.region") from None
        try:
            access = resolver.access(settings)
        except AwsError as error:
            if settings.method == "environment-api-key":
                raise ProviderError(
                    str(error), reason="api.setup.variable", name=BEARER_VARIABLE
                ) from None
            raise ProviderError(str(error), reason="api.setup.credentials") from None
        return BedrockPlan(region, settings.base_url, access, dict(metadata))

    def api_headers(self, spec: ApiModelSpec) -> dict[str, str]:
        """The user's own headers with their ``${VAR}`` references filled in."""
        return {
            name: _ENV_ANY.sub(lambda m: self._variable(m.group(1)), value)
            for name, value in spec.headers
        }

    def _variable_or_none(self, name: str) -> str | None:
        return _lookup(self._environ, name) or _lookup(self._registry(), name)

    def _variable(self, name: str) -> str:
        value = _lookup(self._environ, name) or _lookup(self._registry(), name)
        if value:
            return value
        raise ProviderError(
            f"环境变量 {name} 没有设置：设置它之后再发送（不需要重启 WittyCode）。",
            reason="api.setup.variable",
            name=name,
        )

    # ----------------------------------------------------------------------------------------------- public writes

    def save(self, draft: dict) -> dict:
        spec = _parse_draft(draft)
        if conflict := spec.header_conflict():
            raise ProviderError(conflict)
        with self._lock:
            state = self._load(writing=True)
            target = next((g for g in state.groups if g.id == spec.id), None)
            for group in state.groups:
                if group is not target and group.key == spec.key:
                    raise ProviderError(
                        f"已经有一个 Provider 用了同样的接口类型和地址：「{group.name}」，请直接编辑它。"
                    )
            members = [(i, state.entries[i]) for i in target.indices] if target else []

            existing_entries = [entry for _, entry in members]
            headers = self._draft_headers(spec, existing_entries)
            credential = _NO_KEY
            if spec.key_mode == "inline":
                credential = self._retained_key(spec, existing_entries)
            elif spec.key_mode == "protected":
                credential = _Key(
                    "protected", "", protected=self._save_keys(spec, existing_entries)
                )

            pool = list(members)
            updated: dict[int, dict] = {}
            added: list[dict] = []
            for row in spec.models:
                match = next((p for p in pool if p[1]["model"].strip() == row.id), None)
                if match is not None:
                    pool.remove(match)
                built = _build_entry(match[1] if match else None, spec, row, headers, credential)
                if match is None:
                    added.append(built)
                else:
                    updated[match[0]] = built

            if target is None:
                entries = [*state.entries, *added]
            else:
                last = target.indices[-1]
                entries = []
                for index, existing in enumerate(state.entries):
                    if index in updated:
                        entries.append(updated[index])
                    elif index not in target.indices:
                        entries.append(existing)
                    if index == last:
                        entries.extend(added)

            record: dict[str, Any] = {
                "id": spec.id,
                "name": spec.name,
                "kind": spec.kind,
                "baseUrl": spec.base_url,
            }
            if spec.kind == BEDROCK:
                record["region"] = spec.key[1]
            records: list[dict] = []
            placed = False
            for old in state.records:
                if old["id"] == spec.id:
                    if not placed:
                        records.append(record)
                        placed = True
                elif _record_key(old) != spec.key:
                    records.append(old)
            if not placed:
                records.append(record)
            live = {g.key for g in _build_groups(entries, records)}
            records = [r for r in records if _record_key(r) in live]

            if entries != state.entries:
                state.doc["customModels"] = entries
                self._write_settings(state.doc)
            if records != state.records:
                self._write_sidecar(records)
            saved = next((g for g in _build_groups(entries, records) if g.id == spec.id), None)
            if saved is None:
                raise ProviderError(
                    "保存后在 settings.json 里找不到这个 Provider 的模型，请检查模型 ID 和地址。"
                )
            return _provider_view(saved, entries)

    def remove(self, provider_id: str) -> None:
        with self._lock:
            state = self._load(writing=True)
            target = next((g for g in state.groups if g.id == provider_id), None)
            if target is not None:
                gone = set(target.indices)
                state.doc["customModels"] = [
                    e for i, e in enumerate(state.entries) if i not in gone
                ]
                self._write_settings(state.doc)
            records = [r for r in state.records if r["id"] != provider_id]
            if records != state.records:
                self._write_sidecar(records)

    # -------------------------------------------------------------------------------------- connection test / models

    async def _discover(self, draft: dict, *, for_models: bool) -> dict:
        group = self.streams
        result = await asyncio.to_thread(
            self._probe,
            draft,
            opener=partial(group.open_probe, self._opener),
            for_models=for_models,
        )
        if group.closed:
            raise asyncio.CancelledError
        return result

    async def test(self, draft: dict) -> dict:
        return await self._discover(draft, for_models=False)

    async def list_models(self, draft: dict) -> list[str]:
        result = await self._discover(draft, for_models=True)
        return list(result.get("models") or [])

    async def model_details(self, draft: dict) -> list[dict[str, Any]]:
        """The server's model ids and figures, with exact documented windows as a fallback and their source marked."""
        result = await self._discover(draft, for_models=True)
        figures = {entry["id"]: entry for entry in result.get("details") or ()}
        models = []
        for model_id in result.get("models") or ():
            entry = dict(figures.get(model_id, {"id": model_id}))
            if entry.get("contextWindow"):
                entry["contextSource"] = "server"
            elif window := known_window(model_id):
                entry.update(contextWindow=window, contextSource="catalog")
            models.append(entry)
        return models

    def _probe(self, draft: Any, *, opener: Callable, for_models: bool) -> dict[str, Any]:
        try:
            spec = _parse_draft(draft, connection_only=True)
            conflict = spec.header_conflict()
            if not conflict:
                return self._probe_unchecked(spec, opener)
        except ProviderError as error:
            return _fail(str(error))
        except Exception as error:  # a test must never take the page down
            log.warning("provider test failed unexpectedly: %s", type(error).__name__)
            return _fail(f"测试时出了意外：{type(error).__name__}")
        if for_models:
            raise ProviderError(conflict)  # an invalid draft is not an empty model list
        return _fail(conflict)

    def _probe_unchecked(self, spec: _Draft, opener: Callable) -> dict[str, Any]:
        if spec.kind == BEDROCK:
            return {"ok": False, "text": BEDROCK_TEST_NOTE, "ms": None, "models": None}
        members = []
        with self._lock:
            try:
                state = self._load()
            except ProviderError:
                pass  # a new, unsaved connection can still be tested
            else:
                group = next((g for g in state.groups if g.id == spec.id), None)
                if group:
                    members = [state.entries[i] for i in group.indices]
        overrides = self._draft_headers(spec, members)
        key = self._credential(spec, members)

        return discover_models(spec, key, overrides, expand=self._expand, opener=opener)

    @staticmethod
    def _same_endpoint(spec: _Draft, members: Sequence[dict]) -> bool:
        return (
            bool(members)
            and not isinstance(members[0].get("bedrock"), dict)
            and (
                endpoint(spec.kind, spec.base_url)
                == endpoint(members[0]["provider"], _text(members[0].get("baseUrl")))
            )
        )

    def _draft_headers(self, spec: _Draft, members: Sequence[dict]) -> dict[str, str]:
        # Do not carry a masked Config-file credential header to a different HTTP endpoint either.
        use_stored_headers = (spec.kind == BEDROCK and members) or self._same_endpoint(
            spec, members
        )
        raw = members[0].get("extraHeaders") if use_stored_headers else None
        return _resolve_headers(spec.headers, raw if isinstance(raw, dict) else {})

    def _retained_key(self, spec: _Draft, members: Sequence[dict]) -> _Key:
        stored = _group_key_info(members)
        if spec.key_mode == "inline":
            if stored.mode != "inline":
                raise ProviderError(
                    "这个 Provider 的配置里没有保存的明文密钥，请选择其他密钥来源。"
                )
            if spec.key_hint not in ("", stored.hint):
                raise ProviderError("密钥不能直接写进配置：请改用环境变量或选择「直接输入」。")
        elif stored.mode != "protected":
            raise ProviderError("请先输入 API Key。")
        if not self._same_endpoint(spec, members):
            raise ProviderError(
                "接口类型或 Base URL 已更改。请为新接口重新输入 API Key，或选择其他密钥来源。"
            )
        return stored

    def _save_keys(self, spec: _Draft, members: Sequence[dict]) -> tuple[tuple[str, str], ...]:
        stored = (
            self._retained_key(spec, members).protected
            if not spec.key_edits or any(edit.stored_index is not None for edit in spec.key_edits)
            else ()
        )
        if not spec.key_edits:
            for _, blob in stored or (("", ""),):
                _open_key(blob, spec.kind, spec.base_url)
            return stored
        keys = []
        for edit in spec.key_edits:
            if edit.key:
                try:
                    blob = seal(edit.key, spec.kind, spec.base_url)
                except ProviderSecretError as error:
                    raise ProviderError(str(error)) from None
            else:
                blob = stored[_key_index(edit.stored_index, len(stored))][1]
                _open_key(blob, spec.kind, spec.base_url)
            keys.append((edit.name, blob))
        return tuple(keys)

    def _credential(self, spec: _Draft, members: Sequence[dict]) -> str | None:
        # A connection probe is provider-wide and uses the first configured key.
        if spec.key_mode == "env":
            return self._env_value(_env_names(spec.key_hint)[0], "请求没有带密钥")
        if spec.key_mode == "inline":
            return self._retained_key(spec, members).secret
        if spec.key_mode == "protected":
            edit = spec.key_edits[0] if spec.key_edits else None
            if edit and edit.key:
                return edit.key
            stored = self._retained_key(spec, members).protected
            index = _key_index(edit.stored_index, len(stored)) if edit else 0
            return _open_key(stored[index][1] if stored else None, spec.kind, spec.base_url)
        return None

    def _env_value(self, name: str, consequence: str) -> str:
        value = _lookup(self._environ, name)
        if value:
            return value
        if _lookup(self._registry(), name):
            raise ProviderError(
                f"环境变量 {name} 是在 WittyCode 启动之后设置的：重启 WittyCode 再试"
            )
        raise ProviderError(f"环境变量 {name} 没有设置，{consequence}")

    def _expand(self, value: str, header: str) -> str:
        return _ENV_ANY.sub(lambda m: self._env_value(m.group(1), f"请求头 {header} 要用它"), value)

    def _registry(self) -> Mapping[str, str]:
        try:
            return self._registry_env() or {}
        except Exception:
            return {}

    # ------------------------------------------------------------------------------------------------- file access

    def _load(self, *, writing: bool = False) -> _State:
        doc = self._read_settings()
        raw = doc.get("customModels")
        if raw is not None and not isinstance(raw, list):
            if writing:
                raise ProviderError(
                    "settings.json 里的 customModels 不是数组，WittyCode 没有改动它。"
                )
            raw = []
        entries = raw if isinstance(raw, list) else []
        records = self._read_sidecar()
        return _State(doc, entries, records, _build_groups(entries, records))

    def secret_environment_names(self) -> tuple[str, ...]:
        """Configured variable references must not leak into commands, even when their names look ordinary."""
        return tuple(
            sorted(set(_ENV_ANY.findall(json.dumps(self._read_settings(), ensure_ascii=False))))
        )

    def _read_settings(self) -> dict:
        try:
            data = self.models_file.read_bytes()
        except FileNotFoundError:
            return {}
        except OSError:
            raise ProviderError("读不了 settings.json，WittyCode 没有改动它。") from None
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise ProviderError("settings.json 不是 UTF-8 文本，WittyCode 没有改动它。") from None
        if not text.strip():
            return {}
        try:
            doc = json.loads(text)
        except ValueError:
            raise ProviderError(
                "settings.json 不是合法的 JSON，WittyCode 没有改动它：请先修好这个文件。"
            ) from None
        if not isinstance(doc, dict):
            raise ProviderError("settings.json 的最外层不是对象，WittyCode 没有改动它。")
        return doc

    def _read_sidecar(self) -> list[dict]:
        try:
            data = json.loads(self.sidecar.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return []
        records = data.get("providers") if isinstance(data, dict) else None
        return [r for r in records if _valid_record(r)] if isinstance(records, list) else []

    def _write_settings(self, doc: dict) -> None:
        path = self.models_file
        backup = path.with_name(path.name + BACKUP_SUFFIX)
        try:
            if path.exists() and not backup.exists():
                before = self._read_settings()
                rows = before.get("customModels", [])
                if isinstance(rows, list) and any(
                    isinstance(row, dict)
                    and (PROTECTED_KEY_FIELD in row or PROTECTED_KEYS_FIELD in row)
                    for row in rows
                ):
                    # Do not give a replaced/deleted protected key a second home in the automatic backup.
                    for row in rows:
                        if isinstance(row, dict):
                            row.pop(PROTECTED_KEY_FIELD, None)
                            row.pop(PROTECTED_KEYS_FIELD, None)
                    self._atomic_write(
                        backup,
                        json.dumps(before, indent=2, ensure_ascii=False) + "\n",
                        "没法备份 models.json，所以没有改动它。",
                    )
                else:
                    shutil.copy2(path, backup)
        except OSError:
            raise ProviderError("没法备份 settings.json，所以没有改动它。") from None
        self._atomic_write(
            path,
            json.dumps(doc, indent=2, ensure_ascii=False) + "\n",
            "写不了 settings.json，可能被别的程序占用了。",
        )

    def _write_sidecar(self, records: list[dict]) -> None:
        payload = (
            json.dumps({"version": 1, "providers": records}, indent=2, ensure_ascii=False) + "\n"
        )
        try:
            self._atomic_write(self.sidecar, payload, "")
        except ProviderError:
            log.warning("could not save the provider names to %s", self.sidecar)

    @staticmethod
    def _atomic_write(path: Path, payload: str, failure: str) -> None:
        temporary = path.with_name(path.name + ".wittycode-tmp")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(payload, encoding="utf-8", newline="\n")
            for attempt in range(5):
                try:
                    os.replace(temporary, path)
                    return
                except PermissionError:
                    if attempt == 4:
                        raise
                    time.sleep(0.1)
        except OSError:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
            raise ProviderError(failure or "写文件失败。") from None
