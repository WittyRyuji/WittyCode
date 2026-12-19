# --------------------------------------------------------------------------
# Info      :   Fetch model metadata at a configured API endpoint without changing provider configuration.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import json
import socket
import ssl
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from core.error.base import WittyError

from core.provider.api.draft import (
    _Draft,
)
from core.provider.api.models import (
    _host,
    _positive_int,
)

REQUEST_TIMEOUT = 10.0

MAX_BODY_BYTES = 1_048_576


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, url):
        # Inference does not follow redirects either. Never forward credentials to a second destination in a probe.
        return None


def _model_ids(payload: Any) -> list[str] | None:
    rows = None
    if isinstance(payload, dict):
        rows = next(
            (payload[k] for k in ("data", "models") if isinstance(payload.get(k), list)), None
        )
    elif isinstance(payload, list):
        rows = payload
    if rows is None:
        return None
    ids: list[str] = []
    for row in rows:
        if isinstance(row, str):
            value = row
        elif isinstance(row, dict):
            value = row.get("id") or row.get("model")
            if not value and isinstance(row.get("name"), str):
                value = row["name"].removeprefix("models/")
        else:
            continue
        if isinstance(value, str) and value and value not in ids:
            ids.append(value)
    return ids


_WINDOW_KEYS = (
    "context_window",
    "context_length",
    "max_context_length",
    "max_input_tokens",
    "inputTokenLimit",
    "max_model_len",
    "contextWindow",
    "context_size",
    "max_context_window",
    "maxContextLimit",
)
_OUTPUT_KEYS = (
    "max_output_tokens",
    "max_completion_tokens",
    "outputTokenLimit",
    "max_tokens",
    "maxOutputTokens",
)
_FIGURE_SOURCES = (None, "top_provider", "capabilities", "limits")
"""Where a server puts the figures: on the entry (Anthropic, Gemini, Together, Mistral, vLLM, LiteLLM) or in a nested object
(OpenRouter's ``top_provider``). OpenAI's own ``/v1/models`` has none of them: its entries are ``id``, ``object``, ``created``,
``owned_by``."""


def _figure(row: Mapping[str, Any], keys: Sequence[str]) -> int | None:
    for source in _FIGURE_SOURCES:
        holder = row if source is None else row.get(source)
        if not isinstance(holder, Mapping):
            continue
        for key in keys:
            value = _positive_int(holder.get(key))
            if value:
                return value
    return None


def _model_details(payload: Any) -> list[dict[str, Any]]:
    """What a server's model list says about each model besides its id: ``contextWindow`` and ``maxOutput`` where it gives them.
    Only models that have at least one figure are listed."""
    rows = None
    if isinstance(payload, dict):
        rows = next(
            (payload[k] for k in ("data", "models") if isinstance(payload.get(k), list)), None
        )
    elif isinstance(payload, list):
        rows = payload
    details: list[dict[str, Any]] = []
    for row in rows or ():
        if not isinstance(row, dict):
            continue
        value = row.get("id") or row.get("model")
        if not value and isinstance(row.get("name"), str):
            value = row["name"].removeprefix("models/")
        if not isinstance(value, str) or not value:
            continue
        window = _figure(row, _WINDOW_KEYS)
        output = _figure(row, _OUTPUT_KEYS)
        if window and output and output >= window:
            output = None  # (a "max_tokens" that is the window itself is not the answer's limit)
        if window or output:
            entry: dict[str, Any] = {"id": value}
            if window:
                entry["contextWindow"] = window
            if output:
                entry["maxOutput"] = output
            if all(entry["id"] != seen["id"] for seen in details):
                details.append(entry)
    return details


def _models_url(draft: _Draft) -> str:
    base = draft.base_url.rstrip("/")
    if draft.kind == "anthropic":
        return base + ("/models" if base.endswith("/v1") else "/v1/models")
    return base + "/models"


def _http_problem(code: int) -> WittyError:
    reason = {
        401: "api.probe.key",
        403: "api.probe.denied",
        404: "api.probe.missing",
        429: "api.probe.quota",
    }.get(code)
    return WittyError(
        reason or ("api.probe.upstream" if code >= 500 else "api.probe.http"),
        backend="api",
        sent="yes",
        params={} if reason else {"status": code},
        detail={"status": code},
    )


def _network_problem(host: str, error: BaseException) -> WittyError:
    reason = error.reason if isinstance(error, urllib.error.URLError) else error
    if isinstance(reason, TimeoutError):
        return WittyError(
            "api.probe.timeout",
            backend="api",
            params={"host": host, "seconds": int(REQUEST_TIMEOUT)},
        )
    if isinstance(reason, ConnectionRefusedError) or getattr(reason, "winerror", None) == 10061:
        return WittyError("api.probe.refused", backend="api", params={"host": host}, sent="no")
    if isinstance(reason, ssl.SSLError):
        return WittyError("api.probe.certificate", backend="api", params={"host": host})
    if isinstance(reason, socket.gaierror):
        return WittyError("api.probe.dns", backend="api", params={"host": host}, sent="no")
    return WittyError("api.probe.network", backend="api", params={"host": host})


def _fail(error: WittyError) -> dict[str, Any]:
    return {"ok": False, "error": error, "ms": None, "models": None}


def discover_models(
    spec: _Draft,
    key: str | None,
    overrides: Mapping[str, str],
    *,
    expand: Callable[[str, str], str],
    opener: Callable[..., Any],
) -> dict[str, Any]:
    """Read the configured model list; never save the draft or follow a redirect with its credential."""
    headers = {"Accept": "application/json", "User-Agent": "WittyCode"}
    if spec.kind == "anthropic":
        headers["anthropic-version"] = "2023-06-01"
        if key:
            headers["Authorization" if spec.bearer else "x-api-key"] = (
                f"Bearer {key}" if spec.bearer else key
            )
    elif key:
        headers["Authorization"] = f"Bearer {key}"
    for name, value in overrides.items():
        for existing in [k for k in headers if k.lower() == name.lower()]:
            del headers[existing]
        headers[name] = expand(value, name)

    host = _host(spec.base_url)
    request = urllib.request.Request(_models_url(spec), headers=headers, method="GET")
    started = time.perf_counter()
    try:
        with opener(request, timeout=REQUEST_TIMEOUT) as response:
            body = response.read(MAX_BODY_BYTES)
    except urllib.error.HTTPError as error:
        code = error.code
        try:
            error.close()
        except Exception:  # an HTTPError built without a body has nothing to close
            pass
        # Servers can put arbitrary text (including the supplied key) in the HTTP reason.
        return _fail(_http_problem(code))
    except (urllib.error.URLError, OSError) as error:
        return _fail(_network_problem(host, error))
    elapsed = max(0, int((time.perf_counter() - started) * 1000))
    try:
        payload = json.loads(body.decode("utf-8", "replace"))
        ids = _model_ids(payload)
        details = _model_details(payload)
    except ValueError:
        ids, details = None, []
    if spec.key_mode == "protected" and key:
        # A broken endpoint may reflect the Authorization header in its advertised model ids.
        ids = [model_id for model_id in ids if key not in model_id] if ids is not None else None
        details = [entry for entry in details if key not in entry["id"]]
    return {"ok": True, "ms": elapsed, "models": ids, "details": details}
