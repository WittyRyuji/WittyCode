# --------------------------------------------------------------------------
# Info      :   Read the Plan model directory and stream one Responses request.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   Never start a session or execute tools from a model transport.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import json
import logging
from urllib.parse import urlsplit
import os
import re
from collections.abc import AsyncIterator
from dataclasses import fields

from core.provider.inference import Event, Shape, forced_function
from core.harness.errors import WittyHarnessError
from core.provider.chatgpt.errors import classify
from core.provider.common.http import stream_idle_timeout
from core.provider.model import ModelInfo
from core.provider.chatgpt.models import FALLBACK_MODELS, models_from_result
from core.provider.common.responses import for_responses, read_stream

log = logging.getLogger(__name__)
SHAPE_ENV = "WITTYCODE_CHATGPT_SHAPE"


def shape_from_env(env: dict[str, str] | None = None) -> Shape:
    """``Shape`` with the fields ``WITTYCODE_CHATGPT_SHAPE`` names (a JSON object); a bad value is ignored."""
    raw = (env if env is not None else os.environ).get(SHAPE_ENV, "").strip()
    if not raw:
        return Shape()
    try:
        values = json.loads(raw)
    except ValueError:
        log.warning("%s is not JSON: ignored", SHAPE_ENV)
        return Shape()
    known = {field.name for field in fields(Shape)}
    if not isinstance(values, dict) or not set(values) <= known:
        log.warning(
            "%s must be an object with fields of Shape (%s): ignored",
            SHAPE_ENV,
            ", ".join(sorted(known)),
        )
        return Shape()
    return Shape(**values)


class ChatGPTTransport:
    def __init__(self, *, accounts, tokens, http, base_url, originator, model_info):
        self.accounts, self.tokens, self.http = accounts, tokens, http
        self.base_url, self.originator = base_url, originator
        self.model_info = model_info

    async def stream(self, request, *, speed=None) -> AsyncIterator[Event]:
        model = str(request.get("model") or "")
        speed = speed if speed is not None and speed.model == model else None
        client_id = speed.client_id if speed is not None else self.accounts.active_id()
        token = await self.tokens.access_token(client_id)
        info = self.model_info(model)
        session_id = request.get("wc_session")
        body = {
            key: value
            for key, value in request.items()
            if not key.startswith("wc_") and key != "service_tier"
        }
        if speed is not None:
            body["service_tier"] = speed.tier
        origin = urlsplit(self.base_url).netloc.lower()
        body["input"] = for_responses(
            request.get("input") or (),
            supports_images=info is not None and info.supports_images,
            origin=origin,
        )
        for attempt in range(2):
            headers = {
                "Authorization": f"Bearer {token}",
                "Accept": "text/event-stream",
                "originator": self.originator,
            }
            if isinstance(session_id, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", session_id):
                headers["session_id"] = session_id
            lines = self.http.stream_lines(
                "POST",
                f"{self.base_url}/responses",
                headers=headers,
                json_body=body,
                timeout=stream_idle_timeout(request),
            )
            begun = False
            retry = False
            try:
                async for event in read_stream(lines):
                    begun = True
                    yield event
            except WittyHarnessError as error:
                if error.status != 401 or attempt or begun or forced_function(request):
                    failure = classify(error)
                    if failure is error:
                        raise
                    raise failure from None
                retry = True
            finally:
                await lines.aclose()
            if not retry:
                return
            token = await self.tokens.access_token(client_id, rejected=token)

    async def models(self, client_id: str | None) -> list[ModelInfo]:
        if client_id is None:
            return list(FALLBACK_MODELS)
        try:
            token = await self.tokens.access_token(client_id)
            response = await self.http.request(
                "GET",
                f"{self.base_url}/models",
                headers={"Authorization": f"Bearer {token}"},
                timeout=20.0,
            )
        except WittyHarnessError as error:
            log.warning("the ChatGPT model list could not be read: %s", error)
            return list(FALLBACK_MODELS)
        if response.status != 200:
            log.warning("the ChatGPT model list answered HTTP %s", response.status)
            return list(FALLBACK_MODELS)
        try:
            models = models_from_result(response.json())
        except ValueError:
            models = []
        return models or list(FALLBACK_MODELS)
