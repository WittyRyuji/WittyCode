# --------------------------------------------------------------------------
# Info      :   Model capability records, endpoint groups and masked catalog views.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import copy
import hashlib
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from core.provider.model import ModelInfo
from typing import Any
from urllib.parse import urlsplit

from core.provider.common.aws_sigv4 import Access, BedrockSettings
from core.provider.api.keys import (
    PROTECTED_KEY_FIELD,
    PROTECTED_KEYS_FIELD,
    ProviderSecretError,
    unpack_keys,
    unseal,
)

KINDS = ("anthropic", "openai", "generic-chat-completion-api", "bedrock-converse")
BEDROCK = "bedrock-converse"
EFFORTS = ("off", "minimal", "low", "medium", "high", "xhigh", "max")
BEDROCK_METHODS = ("aws-credentials", "credentials-command", "environment-api-key")

DEFAULT_THINKING = 8192
"""The thought budget of an entry with ``enableThinking`` and no ``thinkingMaxTokens``."""
MAX_METADATA = 16

_ENV_REF = re.compile(r"^\$\{[A-Za-z_][A-Za-z0-9_]*\}$")
_ENV_ANY = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_PLACEHOLDER_KEYS = ("YOUR_OPENAI_API_KEY", "YOUR_API_KEY")
_HEADER_NAME = re.compile(r"^[!#$%&'*+.^_`|~0-9A-Za-z-]+$")
_SECRET_HEADER = re.compile(
    r"authorization|api[-_]?key|token|secret|passw|credential|cookie", re.IGNORECASE
)
_API_KEY_HEADER = re.compile(r"(?:^|[-_])api[-_]?key$", re.IGNORECASE)
_AUTH_SCHEME = re.compile(r"^\s*(bearer|basic|token|digest)\s+", re.IGNORECASE)
_BULLETS = "\u2022" * 8

# JavaScript's \s, which is what the name rule uses; Python's differs at the edges (U+FEFF, U+001C..U+001F, U+0085).
_JS_SPACE = "\t\n\v\f\r \u00a0\u1680\u2028\u2029\u202f\u205f\u3000\ufeff" + "".join(
    chr(c) for c in range(0x2000, 0x200B)
)
_JS_SPACE_RUN = re.compile("[" + re.escape(_JS_SPACE) + "]+")


class ProviderError(Exception):
    """Keep settings validation separate from facts safe to report on a model request."""

    def __init__(self, message: str, *, reason: str = "api.setup.config", **params: object) -> None:
        super().__init__(message)
        self.reason = reason
        self.params = params


def _custom_name(display_name: str) -> str:
    return _JS_SPACE_RUN.sub("-", display_name.strip(_JS_SPACE))


def custom_model_id(display_name: str, ordinal: int) -> str:
    """The id of a custom model: ``ordinal`` counts earlier usable entries with the same sanitized name."""
    return f"custom:{_custom_name(display_name)}-{ordinal}"


# ---------------------------------------------------------------------------------------------- entries and groups


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _positive_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return value if isinstance(value, int) and value > 0 else None


def _usable(entry: Any) -> bool:
    """Whether the entry can be used (see the module docstring)."""
    if not isinstance(entry, dict) or not _text(entry.get("model")):
        return False
    provider = entry.get("provider")
    bedrock = entry.get("bedrock")
    if provider not in KINDS or entry.get("apiKey") in _PLACEHOLDER_KEYS:
        return False
    if not (_text(entry.get("baseUrl")) or isinstance(bedrock, dict)):
        return False
    if provider == BEDROCK and not isinstance(bedrock, dict):
        return False
    if isinstance(bedrock, dict):
        if provider == "generic-chat-completion-api":
            return False
        if bedrock.get("authMethod") == "credentials-command" and not _text(
            bedrock.get("awsCredentialExport")
        ):
            return False
    return not (
        entry.get("authMode") == "bearer" and (provider != "anthropic" or isinstance(bedrock, dict))
    )


def _norm_url(url: str) -> str:
    text = url.strip()
    try:
        parts = urlsplit(text)
    except ValueError:
        return text.rstrip("/")
    if not parts.scheme or not parts.netloc:
        return text.rstrip("/")
    query = f"?{parts.query}" if parts.query else ""
    return f"{parts.scheme.lower()}://{parts.netloc.lower()}{parts.path.rstrip('/')}{query}"


def _host(url: str) -> str:
    try:
        return urlsplit(url).netloc.rsplit("@", 1)[-1]
    except ValueError:
        return ""


def _group_key(entry: dict) -> tuple[str, str]:
    bedrock = entry.get("bedrock")
    if isinstance(bedrock, dict):
        return (BEDROCK, _text(bedrock.get("awsRegion")))
    return (entry["provider"], _norm_url(_text(entry.get("baseUrl"))))


def _auto_id(key: tuple[str, str]) -> str:
    return "auto-" + hashlib.sha1("\0".join(key).encode("utf-8")).hexdigest()[:10]


def _auto_name(key: tuple[str, str], entry: dict) -> str:
    if key[0] == BEDROCK:
        return f"AWS Bedrock \u00b7 {key[1]}" if key[1] else "AWS Bedrock"
    return _host(_text(entry.get("baseUrl"))) or "API Provider"


def _valid_record(record: Any) -> bool:
    return (
        isinstance(record, dict)
        and bool(_text(record.get("id")))
        and isinstance(record.get("name"), str)
        and record.get("kind") in KINDS
    )


def _record_key(record: dict) -> tuple[str, str]:
    if record["kind"] == BEDROCK:
        return (BEDROCK, _text(record.get("region")))
    return (record["kind"], _norm_url(_text(record.get("baseUrl"))))


@dataclass
class _Group:
    id: str
    name: str
    kind: str
    key: tuple[str, str]
    indices: list[int] = field(default_factory=list)


def _build_groups(entries: Sequence[Any], records: Sequence[dict]) -> list[_Group]:
    by_key: dict[tuple[str, str], dict] = {}
    used: set[str] = set()
    for record in records:
        key = _record_key(record)
        if key not in by_key and record["id"] not in used:
            by_key[key] = record
            used.add(record["id"])
    groups: dict[tuple[str, str], _Group] = {}
    for index, entry in enumerate(entries):
        if not _usable(entry):
            continue
        key = _group_key(entry)
        group = groups.get(key)
        if group is None:
            record = by_key.get(key)
            name = _text(record["name"]) if record else ""
            group = groups[key] = _Group(
                id=record["id"] if record else _auto_id(key),
                name=name or _auto_name(key, entry),
                kind=key[0],
                key=key,
            )
        group.indices.append(index)
    return list(groups.values())


def _display_of(entry: dict) -> str:
    return entry["displayName"] if isinstance(entry.get("displayName"), str) else entry["model"]


def _custom_ids(entries: Sequence[Any]) -> list[tuple[int, str, str]]:
    """(index in the file, the model's id, the id of the older position-based rule) for each usable entry."""
    seen: dict[str, int] = {}
    out: list[tuple[int, str, str]] = []
    for position, (index, entry) in enumerate((i, e) for i, e in enumerate(entries) if _usable(e)):
        display = _display_of(entry)
        name = _custom_name(display)
        ordinal = seen.get(name, 0)
        seen[name] = ordinal + 1
        explicit = entry.get("id") if isinstance(entry.get("id"), str) else None
        out.append(
            (
                index,
                explicit if explicit is not None else custom_model_id(display, ordinal),
                custom_model_id(display, position),
            )
        )
    return out


# --------------------------------------------------------------------------------------------------- keys and masks


def _mask(secret: str) -> str:
    return secret[:3] + _BULLETS + secret[-4:] if len(secret) >= 12 else _BULLETS


@dataclass(frozen=True)
class _Key:
    mode: str
    hint: str
    env_names: tuple[str, ...] = ()
    secret: str | None = field(default=None, repr=False)
    protected: tuple[tuple[str, str], ...] = field(default=(), repr=False)  # (name, ciphertext)


_NO_KEY = _Key("none", "")


@dataclass(frozen=True)
class ApiModelSpec:
    """A model of an API provider as WittyCode's own agent loop needs it (``ApiAccount.api_models``)."""

    id: str
    """The application's id for it: ``api:<provider id>:<custom id>``."""
    native: str
    """The id the API knows."""
    display: str
    provider_id: str
    provider_name: str
    kind: str
    """``anthropic`` | ``openai`` | ``generic-chat-completion-api`` | ``bedrock-converse``."""
    base_url: str
    window: int | None
    max_output: int | None
    reasoning: str
    """The level the entry sets (``""``: none, the model has no reasoning control here)."""
    images: bool
    bearer: bool
    headers: tuple[tuple[str, str], ...]
    extra_args: dict
    key: _Key = field(repr=False)
    selected_key_index: int = 0
    """Which key to use when multiple keys are available (0-based index)."""
    bedrock: BedrockSettings | None = None
    """The entry's ``bedrock`` block as written (``${VAR}`` not yet filled in): the model is on Amazon Bedrock, whatever its ``kind``."""
    thinking: int | None = None
    """The thought budget of an entry that turned extended thinking on (``enableThinking``, ``thinkingMaxTokens``)."""
    reasoning_args: dict[str, dict[str, Any]] = field(default_factory=dict)
    supported_efforts: tuple[str, ...] | None = None
    """Exact provider-specific levels, if known. Custom providers retain the general list."""

    @property
    def efforts(self) -> tuple[str, ...]:
        if self.supported_efforts is not None:
            return self.supported_efforts
        return EFFORTS if self.reasoning else ()


@dataclass(frozen=True)
class BedrockPlan:
    """Where and how one request to a Bedrock model goes (``ApiAccount.bedrock_plan``)."""

    region: str
    base_url: str
    """The user's ``bedrockBaseUrl`` (``""``: the regional endpoint)."""
    access: Access = field(repr=False)
    metadata: dict[str, str]


_METADATA_TEXT = re.compile(r"^[\w\s:_@$#=/+,.-]*$")


def _bedrock_settings(block: Any) -> BedrockSettings | None:
    if not isinstance(block, dict):
        return None
    tags = block.get("requestMetadata")
    method = block.get("authMethod")
    return BedrockSettings(
        method=method if method in BEDROCK_METHODS else "",
        region=_text(block.get("awsRegion")),
        profile=_text(block.get("awsProfile")),
        base_url=_text(block.get("bedrockBaseUrl")),
        auth_refresh=_text(block.get("awsAuthRefresh")),
        credential_export=_text(block.get("awsCredentialExport")),
        metadata=tuple((str(k), str(v)) for k, v in tags.items() if isinstance(v, str))
        if isinstance(tags, dict)
        else (),
    )


def _check_metadata(pairs: Sequence[tuple[str, str]]) -> None:
    """AWS's limits on request metadata; exceeding one fails every call of the model, so it is said here with the key."""
    if len(pairs) > MAX_METADATA:
        raise ProviderError(
            f"requestMetadata 最多 {MAX_METADATA} 项，现在有 {len(pairs)} 项。",
            reason="api.setup.metadata",
        )
    for key, value in pairs:
        if (
            not 1 <= len(key) <= 256
            or len(value) > 256
            or not _METADATA_TEXT.match(key)
            or not _METADATA_TEXT.match(value)
        ):
            raise ProviderError(
                f"requestMetadata 里「{key}」不合 AWS 的限制（键 1–256 个字符、值最多 256 个，只能含字母数字、空白和 : _ @ $ # = / + , . -）。",
                reason="api.setup.metadata",
            )


def _env_names(hint: str) -> tuple[str, ...]:
    parts = [part.strip() for part in hint.split(",")]
    return (
        tuple(part[2:-1] for part in parts)
        if all(_ENV_REF.fullmatch(part) for part in parts)
        else ()
    )


def _entry_key(entry: dict) -> _Key:
    if not isinstance(entry.get("bedrock"), dict):
        if PROTECTED_KEYS_FIELD in entry:
            return _Key("protected", "", protected=unpack_keys(_text(entry[PROTECTED_KEYS_FIELD])))
        if PROTECTED_KEY_FIELD in entry:
            return _Key("protected", "", protected=(("", _text(entry[PROTECTED_KEY_FIELD])),))
    key = entry.get("apiKey")
    if isinstance(key, str) and key.strip():
        if names := _env_names(key):
            return _Key("env", key.strip(), env_names=names)
        return _Key("inline", _mask(key), secret=key)
    return _NO_KEY


def _group_key_info(members: Sequence[dict]) -> _Key:
    for entry in members:
        info = _entry_key(entry)
        if info.mode != "none":
            return info
    return _NO_KEY


def _protected_header_conflict(names: Iterable[str]) -> str:
    for name in names:
        if name.lower() == "host":
            return "直接输入的 API Key 绑定到 Base URL，不允许覆盖 Host 请求头。"
        if name.lower() == "authorization" or _API_KEY_HEADER.search(name):
            return "直接输入的 API Key 不能与高级设置中的 Authorization 或 API Key 请求头并用；请移除冲突的请求头，或改用其他密钥来源。"
    return ""


def _key_index(value: Any, count: int) -> int:
    if type(value) is not int or not 0 <= value < count:
        raise ProviderError(
            "模型所选的 API Key 不存在，请在模型设置中重新选择。", reason="api.setup.selection"
        )
    return value


def _open_key(blob: str | None, kind: str, base_url: str) -> str:
    try:
        return unseal(blob, kind, base_url)
    except ProviderSecretError as error:
        raise ProviderError(str(error), reason="api.setup.decrypt") from None


def _carries_secret(name: str, value: str) -> bool:
    """A header that looks like it carries a credential and has literal text where only ${VAR} references are allowed."""
    if not _SECRET_HEADER.search(name):
        return False
    return bool(_ENV_ANY.sub("", _AUTH_SCHEME.sub("", value)).strip())


def _headers_view(entry: dict) -> list[dict[str, str]]:
    raw = entry.get("extraHeaders")
    if not isinstance(raw, dict):
        return []
    out = []
    for name, value in raw.items():
        text = value if isinstance(value, str) else str(value)
        out.append({"k": str(name), "v": _mask(text) if _carries_secret(str(name), text) else text})
    return out


def _resolve_headers(
    draft_headers: Sequence[tuple[str, str]], existing: Mapping[str, Any]
) -> dict[str, str]:
    known = {str(k).lower(): (str(k), v) for k, v in existing.items() if isinstance(v, str)}
    out: dict[str, str] = {}
    for name, value in draft_headers:
        prior = known.get(name.lower())
        if prior is not None and _carries_secret(*prior) and value == _mask(prior[1]):
            value = prior[1]
        elif _carries_secret(name, value):
            raise ProviderError(f"请求头 {name} 里不能直接写密钥：写成 ${{变量名}}。")
        out[name] = value
    return out


# ------------------------------------------------------------------------------------------------------ views


def _reasoning_args(value: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(value, dict):
        raise ProviderError("思考档位参数要是一个 JSON 对象。")
    for effort, fragment in value.items():
        if effort not in EFFORTS or not isinstance(fragment, dict):
            raise ProviderError(
                "思考档位参数的键只能是 off/minimal/low/medium/high/xhigh/max，值必须是 JSON 对象；片段内的 null 删除对应顶层字段。"
            )
    try:
        json.dumps(value, allow_nan=False)
    except (TypeError, ValueError):
        raise ProviderError("思考档位参数必须是合法 JSON，不能包含 NaN 或 Infinity。") from None
    return copy.deepcopy(value)


def _model_view(entry: dict) -> dict[str, Any]:
    display = entry.get("displayName")
    reasoning = entry.get("reasoningEffort")
    no_images = entry.get("noImageSupport")
    if not isinstance(no_images, bool):
        no_images = entry["provider"] == "generic-chat-completion-api"
    view: dict[str, Any] = {
        "id": entry["model"].strip(),
        "displayName": display if isinstance(display, str) else "",
    }
    context = _positive_int(entry.get("maxContextLimit"))
    output = _positive_int(entry.get("maxOutputTokens"))
    # Leave the editable value empty when the bundled specification is being used, so it is not saved as a user override.
    if context:
        view["contextWindow"] = context
    if output:
        view["maxOutput"] = output
    view["reasoning"] = reasoning if reasoning in EFFORTS else ""
    view["images"] = not no_images
    index = entry.get("selectedKeyIndex")
    if type(index) is int and index > 0:
        view["selectedKeyIndex"] = index
    return view


def _provider_view(group: _Group, entries: Sequence[dict]) -> dict[str, Any]:
    members = [entries[i] for i in group.indices]
    first = members[0]
    is_bedrock = group.kind == BEDROCK
    key = _NO_KEY if is_bedrock else _group_key_info(members)
    view: dict[str, Any] = {
        "id": group.id,
        "name": group.name,
        "kind": group.kind,
        "baseUrl": "" if is_bedrock else _text(first.get("baseUrl")),
        "keyMode": key.mode,
        "keyHint": key.hint,
    }
    if len(key.env_names) > 1:
        view["availableKeys"] = [{"name": name} for name in key.env_names]
    elif key.mode == "protected":
        view["availableKeys"] = [{"name": name} for name, _ in key.protected]
    if group.kind == "anthropic" and first.get("authMode") == "bearer":
        view["bearer"] = True
    if is_bedrock:
        bedrock = first["bedrock"]
        method = bedrock.get("authMethod")
        view["bedrock"] = {
            "method": method if method in BEDROCK_METHODS else "aws-credentials",
            "region": _text(bedrock.get("awsRegion")),
            "profile": _text(bedrock.get("awsProfile")),
        }
    view["models"] = [_model_view(m) for m in members]
    view["headers"] = _headers_view(first)
    extra = first.get("extraArgs")
    view["extraArgs"] = (
        json.dumps(extra, ensure_ascii=False) if isinstance(extra, dict) and extra else ""
    )
    if not is_bedrock:
        mappings = [_reasoning_args(member.get("reasoningArgs", {})) for member in members]
        if any(mapping != mappings[0] for mapping in mappings[1:]):
            view["reasoningArgsMixed"] = (
                True  # An unrelated edit must not replace distinct per-entry overrides.
            )
        elif mappings[0]:
            view["reasoningArgs"] = json.dumps(mappings[0], ensure_ascii=False)
    return view


@lru_cache(maxsize=1)
def _models() -> dict[str, dict]:
    return json.loads(Path(__file__).with_name("model_specs.json").read_text(encoding="utf-8"))[
        "models"
    ]


def known_window(model_id: str) -> int | None:
    return _models().get(model_id.strip(), {}).get("contextWindow")


def long_context_threshold(model_id: str) -> int | None:
    """Documented API pricing boundary for exact ids only; subscription usage is not subject to it."""
    return _models().get(model_id.strip(), {}).get("longContextThreshold")


def economic_window(spec, window: int | None) -> int | None:
    """Only documented, direct API billing: do not impose an API surcharge policy on subscriptions/gateways."""
    from urllib.parse import urlsplit

    if spec is None or urlsplit(spec.base_url).hostname != "api.openai.com":
        return window
    threshold = long_context_threshold(spec.native)
    return min(window, threshold) if window and threshold else window


def model_of(spec: ApiModelSpec) -> ModelInfo:
    """The model as the engine lists it."""
    return ModelInfo(
        spec.id,
        spec.display,
        spec.efforts,
        spec.reasoning,
        spec.window,
        f"{spec.provider_name} · {spec.native}",
        spec.images,
    )


class ApiModels:
    def __init__(self, providers, *, excluded_prefixes: tuple[str, ...] = ()) -> None:
        self.providers = providers
        self.excluded_prefixes = excluded_prefixes
        self._specs: tuple[tuple[int, int], list[ApiModelSpec]] | None = None

    def specs(self) -> list[ApiModelSpec]:
        stamp = self.providers.api_stamp()
        if self._specs is None or self._specs[0] != stamp:
            self._specs = (
                stamp,
                [
                    spec
                    for spec in self.providers.api_models()
                    if not spec.id.startswith(self.excluded_prefixes)
                ],
            )
        return self._specs[1]

    def spec(self, model_id: str) -> ApiModelSpec | None:
        return next((spec for spec in self.specs() if spec.id == model_id), None)

    async def list_models(self, *, refresh: bool = False) -> list[ModelInfo]:
        if refresh:
            self.invalidate()
        return [model_of(spec) for spec in self.specs()]

    def model_info(self, model_id: str) -> ModelInfo | None:
        spec = self.spec(model_id)
        return model_of(spec) if spec is not None else None

    def model_window(self, model_id: str) -> int | None:
        spec = self.spec(model_id)
        return spec.window if spec is not None else None

    def invalidate(self) -> None:
        self._specs = None
