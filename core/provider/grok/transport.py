# --------------------------------------------------------------------------
# Info      :   Stream subscription Responses events without executing tools or choosing a billing fallback.
# Author    :   WittyCode contributors
# Date      :   2026-12-12
# Guide     :   Keep Grok subscription credentials and billing separate from Console keys.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator, Mapping
from typing import Any

from core.harness.errors import WittyHarnessError
from core.provider.common import responses
from core.provider.common.http import stream_events
from core.provider.common.route import RESPONSES, Route
from core.provider.grok import account
from core.provider.grok.errors import GrokPlanError, classify
from core.provider.grok.models import _effort
from core.provider.inference import Event
from core.provider.model import ModelInfo
from core.provider.sources import GROK_PREFIX

# Minimum compatibility version for the subscription proxy (see OpenClaw extensions/xai/stream.ts).
_PROXY_CLIENT_VERSION = "1.0.13"


def inference_headers(model: str) -> dict[str, str]:
    # This is the proxy's routing protocol, independent of how the app runs the agent or bills API-key models.
    return {
        "X-XAI-Token-Auth": "xai-grok-cli",
        "x-grok-client-version": _PROXY_CLIENT_VERSION,
        "x-grok-model-override": model,
    }


def prepare_responses(body: dict[str, Any], request: Mapping[str, Any], spec: ModelInfo) -> None:
    for key in (
        "prompt_cache_key",
        "prompt_cache_retention",
        "service_tier",
        "base_url",
        "headers",
    ):
        body.pop(key, None)
    reasoning = body.get("reasoning")
    effort = request.get("wc_reasoning_effort") or (
        reasoning.get("effort") if isinstance(reasoning, Mapping) else None
    )
    if not effort:
        return  # omit the field to use the subscription model's default
    level = _effort(effort)
    if level not in spec.efforts:
        raise GrokPlanError("grok.model.effort")
    if level == "off":
        body["reasoning"] = {"effort": "none"}
        body.pop("include", None)
    else:
        body["reasoning"] = {
            **(reasoning if isinstance(reasoning, Mapping) else {}),
            "effort": level,
        }


class GrokTransport:
    def __init__(self, subscription: account.GrokAccount) -> None:
        self.account = subscription
        self.directory = subscription.directory

    async def stream(self, request: dict[str, Any]) -> AsyncIterator[Event]:
        model, token = await self.account.authorize(str(request.get("model") or ""))
        native = model.id.removeprefix(GROK_PREFIX)
        route = Route(
            RESPONSES,
            account.SUBSCRIPTION_URL,
            native,
            {
                "Accept": "text/event-stream",
                "Authorization": f"Bearer {token}",
                **inference_headers(native),
            },
            supports_images=model.supports_images,
        )
        body = responses.build_body(request, route)
        prepare_responses(body, request, model)
        try:
            async with contextlib.aclosing(
                stream_events(self.account.http, responses, route, body, request, token)
            ) as events:
                async for event in events:
                    yield event
        except WittyHarnessError as error:
            failure = classify(error)
            if failure is error:
                raise
            raise failure from None
