# --------------------------------------------------------------------------
# Info      :   The API providers' models for the engine: which models there are, and a request to…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The API providers' models for the engine: which models there are, and a request to one of them, sent and read.

``ApiTransport`` is what ``ModelSessionEngine`` hands a request whose model is an ``api:...`` one (the engine is the loop's whole
view of "a model": ``stream``, ``model_info``, ``model_window``). The providers themselves (base URL, kind, key, headers, the
window and the answer's room the user gave) are the entries of ``ApiAccount``, which is also what the settings page edits, so
a model added there is usable at once and nothing has to be started or restarted.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Mapping
from contextlib import aclosing
from typing import Any, Protocol
from urllib.parse import urlsplit

from core.provider.openai.errors import ChatGPTError, RequestNotSent
from core.provider.common.http import HttpClient, StreamGroup, stream_events, stream_idle_timeout
from core.provider.model import ModelInfo
from core.provider.inference import Event
from core.provider.common import aws_sigv4 as aws
from core.provider.api import is_api_model
from core.provider.common.route import ANTHROPIC, CHAT, RESPONSES, Route
from core.provider.api.models import (
    BEDROCK,
    ApiModels,
    ApiModelSpec,
    BedrockPlan,
    ProviderError,
    model_of,
)

log = logging.getLogger(__name__)

KIND_OF = {"anthropic": ANTHROPIC, "openai": RESPONSES, "generic-chat-completion-api": CHAT}


class Providers(Protocol):
    directory: ApiModels
    streams: StreamGroup

    def api_key(self, spec: ApiModelSpec) -> str | None: ...
    def api_headers(self, spec: ApiModelSpec) -> dict[str, str]: ...
    def bedrock_plan(self, spec: ApiModelSpec) -> BedrockPlan: ...


def route_of(spec: ApiModelSpec, key: str | None, headers: Mapping[str, str]) -> Route:
    """Where a request to the model goes and how it is signed."""
    kind = KIND_OF[spec.kind]
    sent: dict[str, str] = {"Accept": "text/event-stream"}
    if kind == ANTHROPIC:
        from core.provider.common.anthropic_messages import VERSION

        sent["anthropic-version"] = VERSION
        if key:
            sent["Authorization" if spec.bearer else "x-api-key"] = (
                f"Bearer {key}" if spec.bearer else key
            )
    elif key:
        sent["Authorization"] = f"Bearer {key}"
    for (
        name,
        value,
    ) in headers.items():  # (the user's headers replace ours of the same name, whatever the case)
        for existing in [k for k in sent if k.lower() == name.lower()]:
            del sent[existing]
        sent[name] = value
    return Route(
        kind,
        spec.base_url,
        spec.native,
        sent,
        spec.extra_args,
        spec.max_output,
        spec.thinking,
        spec.reasoning_args if spec.bedrock is None else {},
        supports_images=spec.images,
    )


def api_failure(error: ChatGPTError, spec: ApiModelSpec) -> ChatGPTError:
    """The error for the user: which provider said what, and what to look at. Failures whose own words say it best (a 400 about the
    request, a context that is too long) are left as they are."""
    if error.code == "credential_echo":
        return error.reworded("服务端响应包含 API Key，已停止接收。", "api")
    who = spec.provider_name
    status = error.status
    detail = f"\n{error.message}" if error.message and error.code != "network" else ""
    if spec.bedrock is not None:
        return bedrock_failure(error, spec, detail)
    if error.code == "network":
        return RequestNotSent(
            f"连不上 {who}：{error.message}", code="api", transient=error.transient
        )
    elif status in (401, 403):
        text = f"{who} 没有接受这个密钥（HTTP {status}）：检查密钥是否有效，是否有权使用「{spec.display}」。{detail}"
    elif status == 404:
        text = f"{who} 找不到这个接口或模型「{spec.native}」（HTTP 404）：检查 Base URL 和模型 ID。{detail}"
    elif status == 429:
        text = f"{who} 说请求太频繁或额度用完了（HTTP 429）。{detail}"
    elif status is not None and status >= 500:
        text = f"{who} 暂时出错了（HTTP {status}）。{detail}"
    else:
        return error
    return error.reworded(text, "api")


_EXPIRED = (
    "ExpiredToken",
    "ExpiredTokenException",
    "UnrecognizedClientException",
    "InvalidSignatureException",
    "InvalidClientTokenId",
    "IncompleteSignature",
    "MissingAuthenticationToken",
)


def bedrock_failure(error: ChatGPTError, spec: ApiModelSpec, detail: str) -> ChatGPTError:
    """The error for a request to Bedrock: AWS names the error (``code``), and the usual causes have a usual cure."""
    who, status, code = spec.provider_name, error.status, error.code or ""
    text = error.message.lower()
    if error.code == "network":
        return RequestNotSent(
            f"连不上 {who}：{error.message}", code="api", transient=error.transient
        )
    elif code in _EXPIRED or "security token" in text and "expired" in text:
        message = f"AWS 没有接受这次请求的凭据（{code or 'HTTP ' + str(status)}）：凭据可能过期了，重新登录（例如 aws sso login），或检查密钥和区域。{detail}"
    elif "api key" in text:
        message = f"Bedrock 不认这个 API Key（HTTP {status}）：检查环境变量 {aws.BEARER_VARIABLE} 的值是不是完整的 Bedrock API Key，以及它是否过期、区域对不对。{detail}"
    elif code == "AccessDeniedException" or status == 403:
        message = f"AWS 拒绝了这次请求（HTTP {status}）：这个账号有没有权限调用「{spec.native}」？到 Bedrock 控制台的 Model access 开通它，并检查区域。{detail}"
    elif "on-demand throughput" in text:
        message = f"这个模型不能按需直接调用，要用推理配置文件（inference profile）的 ID：在模型 ID 前加地区前缀（us. / eu. / apac.）或 global.，或填配置文件的 ARN。{detail}"
    elif status == 404 or code == "ResourceNotFoundException":
        message = f"Bedrock 找不到模型「{spec.native}」（HTTP {status}）：检查模型 ID 和区域，这个区域有没有它。{detail}"
    elif status == 429 or code in (
        "ThrottlingException",
        "throttlingException",
        "ServiceQuotaExceededException",
    ):
        message = f"Bedrock 说请求太频繁或额度用完了（{code or 'HTTP 429'}）。{detail}"
    elif status is not None and status >= 500:
        message = f"Bedrock 暂时出错了（HTTP {status}）。{detail}"
    else:
        return error
    return error.reworded(message, "api")


class ApiTransport:
    def __init__(
        self,
        providers: Providers,
        http: HttpClient | None = None,
    ) -> None:
        self.providers = providers
        self.http = http or HttpClient()
        self.directory = providers.directory

    def specs(self) -> list[ApiModelSpec]:
        return self.directory.specs()

    def models(self) -> list[ModelInfo]:
        return [model_of(spec) for spec in self.specs()]

    def spec(self, model_id: str) -> ApiModelSpec | None:
        return self.directory.spec(model_id) if is_api_model(model_id) else None

    async def route(self, spec: ApiModelSpec) -> Route:
        """The route with the key read now (it may need a command or Windows DPAPI)."""
        route, _ = await self._route_and_protected_key(spec)
        return route

    async def _route_and_protected_key(self, spec: ApiModelSpec) -> tuple[Route, str | None]:
        def build() -> tuple[Route, str | None]:
            key = self.providers.api_key(spec)
            return route_of(
                spec, key, self.providers.api_headers(spec)
            ), key if spec.key.mode == "protected" else None

        try:
            return await asyncio.to_thread(build)
        except ProviderError as error:
            raise RequestNotSent(str(error), code="api") from None

    async def stream(self, request: dict[str, Any]) -> AsyncIterator[Event]:
        """Ask the model of the request: its body for the provider's wire format, and the events of the answer."""
        group = self.providers.streams
        model_id = str(request.get("model") or "")
        spec = self.spec(model_id)
        if spec is None:
            raise RequestNotSent(
                "这个模型已经不在 API Provider 的设置里了：在设置里把它加回去，或换一个模型。",
                code="api",
            )
        if spec.window is None:
            raise RequestNotSent(
                f"不知道「{spec.native}」的上下文上限：服务端数据和内置规格表都没有提供。请在设置 › 账号与模型中填写这个模型的上下文窗口后再发送。",
                code="api",
            )
        if spec.bedrock is not None:
            async with aclosing(self._bedrock(spec, request, group)) as events:
                async for event in events:
                    yield event
            return
        route, key = await self._route_and_protected_key(spec)
        if route.kind == CHAT:
            from core.provider.common import chat_completions as protocol
        elif route.kind == ANTHROPIC:
            from core.provider.common import anthropic_messages as protocol
        else:
            from core.provider.common import responses as protocol

        body = protocol.build_body(request, route)
        try:
            async with aclosing(
                stream_events(self.http, protocol, route, body, request, key, group=group)
            ) as events:
                async for event in events:
                    yield event
        except ChatGPTError as error:
            raise api_failure(error, spec) from error

    async def _bedrock(
        self, spec: ApiModelSpec, request: dict[str, Any], group: StreamGroup
    ) -> AsyncIterator[Event]:
        """A request to a model on Amazon Bedrock: the region, endpoint and credentials looked up now, the body for the API the entry's
        ``provider`` names, signed (or sent with the Bedrock API key), and the answer's event stream read."""
        from core.provider.common import bedrock_converse as bedrock

        try:
            plan = await asyncio.to_thread(self.providers.bedrock_plan, spec)
            user_headers = await asyncio.to_thread(self.providers.api_headers, spec)
        except ProviderError as error:
            raise RequestNotSent(str(error), code="api") from error
        kind = spec.kind
        mantle = kind == "openai"
        base = (
            plan.base_url.rstrip("/")
            if plan.base_url
            else (
                f"https://bedrock-mantle.{plan.region}.api.aws/v1"
                if mantle
                else bedrock.endpoint(plan.region)
            )
        )
        wire = {"anthropic": ANTHROPIC, "openai": RESPONSES}.get(kind, "converse")
        route = Route(
            wire,
            base,
            spec.native,
            {},
            spec.extra_args,
            spec.max_output,
            spec.thinking,
            supports_images=spec.images,
        )
        headers: dict[str, str] = {"Content-Type": "application/json", **user_headers}
        if kind == BEDROCK:
            url, body = (
                bedrock.model_url(base, spec.native, "converse-stream"),
                bedrock.build_body(request, route, plan.metadata),
            )
        elif kind == "anthropic":
            url, body = (
                bedrock.model_url(base, spec.native, "invoke-with-response-stream"),
                bedrock.invoke_body(request, route),
            )
            if plan.metadata:
                headers["X-Amzn-Bedrock-Request-Metadata"] = json.dumps(
                    plan.metadata, ensure_ascii=False, separators=(",", ":")
                )
        else:
            from core.provider.common.responses import build_body as responses_build_body

            url, body = base + "/responses", responses_build_body(request, route)
            headers["Accept"] = "text/event-stream"
        data = await asyncio.to_thread(
            lambda: json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        )
        if plan.access.bearer:
            sent = {**headers, "Authorization": f"Bearer {plan.access.bearer}"}
        elif plan.access.credentials is not None:
            service = (
                "bedrock-mantle"
                if mantle and "bedrock-mantle" in urlsplit(url).netloc
                else "bedrock"
            )
            sent = aws.sign(
                "POST", url, headers, data, plan.access.credentials, plan.region, service
            )
        else:
            raise RequestNotSent("没有可用的 AWS 凭据。", code="api")
        origin = urlsplit(base).netloc.lower()
        if kind == "openai":
            lines = self.http.stream_lines(
                "POST",
                url,
                headers=sent,
                body=data,
                timeout=stream_idle_timeout(request),
                group=group,
            )
            from core.provider.common.responses import read_stream as responses_read_stream

            events = responses_read_stream(lines, origin)
            closer = lines
        else:
            chunks = self.http.stream_chunks(
                "POST",
                url,
                headers=sent,
                body=data,
                timeout=stream_idle_timeout(request),
                group=group,
            )
            if kind == BEDROCK:
                events = bedrock.read_stream(chunks, origin)
            else:
                from core.provider.common.anthropic_messages import (
                    read_stream as anthropic_read_stream,
                )

                events = anthropic_read_stream(bedrock.invoke_lines(chunks), origin)
            closer = chunks
        try:
            async for event in events:
                yield event
        except ChatGPTError as error:
            raise api_failure(error, spec) from error
        finally:
            await closer.aclose()
