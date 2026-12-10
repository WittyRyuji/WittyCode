# --------------------------------------------------------------------------
# Info      :   What can go wrong between WittyCode and OpenAI's sign-in and Responses endpoints.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""What can go wrong between WittyCode and OpenAI's sign-in and Responses endpoints.

``ChatGPTError`` carries what the server said (HTTP status, machine-readable ``code``, request id) so a failure is shown
and logged with the facts OpenAI asks for; ``friendly_failure`` words it for the user. The documented usage-limit codes
(``subscription_sharing_*``) have their own texts: OpenAI never moves a request to another billing path by itself, so the
user must be told which limit stopped it and where to change it.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from core.provider.errors import InferenceError, is_transient  # noqa: F401 (re-exported)

USAGE_URL = "https://chatgpt.com/settings/usage"
"""Where the user sees and sets the limits of the apps that use their plan."""


class ChatGPTError(InferenceError):
    """An OpenAI inference, sign-in, or API compatibility error."""

    def reworded(self, message: str, code: str | None = None) -> ChatGPTError:
        """The same failure with a sentence of its own (and, when given, another code): what the user is told, with the facts kept."""
        return ChatGPTError(
            message,
            code=code or self.code,
            status=self.status,
            request_id=self.request_id,
            body=self.body,
            transient=self.transient,
            retry_after=self.retry_after,
        )


class RequestNotSent(ChatGPTError):
    """Local request preparation failed before any inference call could be sent."""

    sent = "no"


class AuthError(ChatGPTError):
    """Signing in or renewing the sign-in failed. ``terminal``: the tokens cannot be used again, sign in anew."""

    def __init__(self, message: str, *, terminal: bool = False, **kwargs: Any) -> None:
        super().__init__(message, **kwargs)
        self.terminal = terminal


class PlanNotEnabled(AuthError):
    """The sign-in worked but ``chatgpt.tokens.use.direct`` was not granted: the plan cannot pay for requests."""


REFRESH_TERMINAL_CODES = frozenset(
    {
        "invalid_grant",
        "invalid_refresh_token",
        "token_expired",
        "refresh_token_expired",
        "refresh_token_invalidated",
        "refresh_token_reused",
    }
)
"""Refresh failures after which the refresh token is useless (the documented list)."""

USAGE_LIMIT_CODES = frozenset({"subscription_sharing_usage_limit_exceeded"})

_TEXTS = {
    "subscription_sharing_user_not_eligible": "这个 ChatGPT 账号（或工作区）不能把套餐用量给应用使用。换一个账号，或改用别的接入方式。",
    "subscription_sharing_usage_limit_exceeded": "ChatGPT 套餐用量到了上限（可能是整个套餐，也可能是给这个应用设的上限）。到 ChatGPT 设置的用量页查看或调整。",
    "subscription_sharing_usage_unavailable": "暂时查不到 ChatGPT 套餐的可用量，稍后再试。",
    "subscription_sharing_unsupported_capability": "这次请求里有 ChatGPT 套餐不支持的内容。",
    "subscription_sharing_route_not_supported": "ChatGPT 套餐用量不支持这个接口。",
    "subscription_sharing_invalid_user": "ChatGPT 登录已经失效，请重新登录。",
    "subscription_sharing_user_unavailable": "暂时取不到你的 ChatGPT 账号信息，稍后再试。",
    "chatpass_v2_scope_not_authorized": "这次授权不包含这项操作的权限：请在设置里重新登录 ChatGPT。",
    "chatpass_v2_invalid_authorization_context": "这次授权不包含这项操作的权限：请在设置里重新登录 ChatGPT。",
}


def error_from_body(status: int, body: bytes, headers: Mapping[str, str]) -> ChatGPTError:
    """The error for an HTTP failure. The body is either ``{"error": {"code", "message", "param"}}`` or, before a
    Responses request starts, ``{"detail": "..."}`` (diagnostic text only), or something else entirely."""
    import json

    request_id = (
        headers.get("x-request-id")
        or headers.get("openai-request-id")
        or headers.get("x-amzn-requestid")
    )
    text = body.decode("utf-8", "replace").strip()
    parsed: Any = None
    try:
        parsed = json.loads(text) if text else None
    except ValueError:
        parsed = None
    code: str | None = None
    message = ""
    if isinstance(parsed, Mapping):
        error = parsed.get("error")
        if isinstance(error, Mapping):
            code = _text(error.get("code")) or _text(error.get("type")) or None
            message = _text(error.get("message"))
            param = _text(error.get("param"))
            if param:
                message = f"{message} (param: {param})" if message else f"param: {param}"
        elif isinstance(error, str):
            code = error
            message = _text(parsed.get("error_description"))
        if not message:
            message = (
                _text(parsed.get("detail"))
                or _text(parsed.get("message"))
                or _text(parsed.get("Message"))
            )  # (AWS capitalises it at times)
    if code is None and headers.get(
        "x-amzn-errortype"
    ):  # (AWS names the error in a header: "ValidationException:http://...")
        code = headers["x-amzn-errortype"].split(":", 1)[0].strip() or None
    if not message:
        message = text[:300] or f"HTTP {status}"
    wait = headers.get("retry-after-ms")
    seconds: float | None = None
    try:
        seconds = (
            float(wait) / 1000
            if wait
            else (float(headers["retry-after"]) if headers.get("retry-after") else None)
        )
    except ValueError:
        seconds = None  # (a date: not worth parsing, the backoff is as good)
    return ChatGPTError(
        message,
        code=code,
        status=status,
        request_id=request_id,
        body=parsed if parsed is not None else text,
        retry_after=seconds,
    )


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


_SIGN_IN_TEXTS = {
    "timeout": "登录等了太久，已经取消。需要的话再点一次 Continue with ChatGPT。",
    "cancelled": "已取消登录。",
    "access_denied": "你在浏览器里拒绝了授权，没有登录。",
    "state_mismatch": "登录回调和这次请求对不上（可能是旧的页面），已丢弃。请重新点 Continue with ChatGPT。",
    "invalid_callback": "浏览器返回的登录结果不完整，请重新点 Continue with ChatGPT。",
    "registration_incomplete": "OpenAI 没有返回这个应用的注册信息，登录没有完成。稍后再试。",
    "client_mismatch": "OpenAI 返回的应用标识和这个账号保存的不一致，已拒绝。请重新登录。",
    "account_mismatch": "浏览器里登录的不是原来那个 ChatGPT 账号，已拒绝。要换账号请用「添加另一个账号」。",
    "invalid_id_token": "OpenAI 返回的登录凭证没有通过校验，已拒绝。稍后再试。",
    "invalid_jwks": "取不到 OpenAI 的验签公钥，登录没有完成。检查网络后再试。",
    "invalid_token_response": "OpenAI 返回的令牌格式不对，登录没有完成。",
    "browser": "打不开浏览器。请检查系统的默认浏览器设置后再试。",
    "listen": "本机的登录回调端口被占用，登录没有开始。关掉占用的程序后再试。",
    "storage": "登录成功了，但保存凭据失败（磁盘或权限问题）。",
    "signed_out": "ChatGPT 已退出登录，请重新登录。",
    "account_changed": "登录记录在更新期间已改变，未使用旧账号的凭据。请核对当前账号。",
    "unknown_account": "所选账号已不在登录列表中。请重新选择账号。",
    "lock_unavailable": "不能锁定登录记录；未更新或撤销凭据。请检查文件权限。",
    "busy": "已经有一次登录在进行了：先在浏览器里完成或取消它。",
}


def friendly_failure(error: BaseException) -> str:
    """What to tell the user about a failed request (the facts are in the log; this is the sentence)."""
    if isinstance(error, PlanNotEnabled):
        return "ChatGPT 已登录，但没有允许应用使用你的套餐。在设置里重新登录并同意「使用 ChatGPT 套餐」。"
    if isinstance(error, ChatGPTError) and error.code == "api":
        return error.message  # (an API provider's: already a sentence that names the provider)
    if isinstance(error, ChatGPTError) and error.code in _SIGN_IN_TEXTS:
        return _SIGN_IN_TEXTS[error.code]
    if isinstance(error, AuthError):
        return (
            "ChatGPT 登录已失效，请在设置里重新登录。"
            if error.terminal
            else f"ChatGPT 登录出错：{error.message}"
        )
    if isinstance(error, ChatGPTError):
        text = _TEXTS.get(error.code or "")
        if text:
            return text
        if error.code == "network":
            return f"连不上 OpenAI：{error.message}"
        if error.status == 401:
            return "ChatGPT 没有接受这次登录凭据：请在设置里重新登录。"
        if error.status == 403:
            return f"OpenAI 拒绝了这次请求（可能是地区或权限限制）：{error.message}"
        if error.status == 429:
            return "请求太频繁或额度用尽，稍后再试；也可以到 ChatGPT 设置的用量页查看。"
        if error.status and error.status >= 500:
            return f"OpenAI 暂时不可用（HTTP {error.status}），稍后再试。"
        return error.message or "请求失败。"
    if isinstance(error, InferenceError):
        return error.message
    return f"{type(error).__name__}: {error}"


def request_refused(error: Exception, *, started: bool) -> bool:
    if isinstance(error, (AuthError, RequestNotSent)):
        return True
    if not isinstance(error, ChatGPTError):
        return False
    if error.status is not None:
        return 400 <= error.status < 500 and error.status != 408
    if error.code == "network":
        # HttpClient reports a pre-send connection failure as network, but a possibly sent body as stream.
        return not started
    # A decoder or redaction failure is not a rejection, even when presented as an API error.
    return error.code in (
        "subscription_sharing_user_not_eligible",
        "subscription_sharing_usage_limit_exceeded",
        "subscription_sharing_unsupported_capability",
        "subscription_sharing_route_not_supported",
        "subscription_sharing_invalid_user",
        "chatpass_v2_scope_not_authorized",
        "chatpass_v2_invalid_authorization_context",
        "invalid_request_error",
        "insufficient_quota",
        "invalid_api_key",
        "context_length_exceeded",
    )
