# --------------------------------------------------------------------------
# Info      :   Keep inference failure facts independent of a provider.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Adapters can add error details without changing runtime retry rules.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Inference exceptions and adapter-neutral retry classification."""

from __future__ import annotations

from typing import Any


class InferenceError(Exception):
    """An inference request failed. ``code`` is the server's own (or ``network`` / ``stream`` for our own findings)."""

    sent = "unknown"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        status: int | None = None,
        request_id: str | None = None,
        body: Any = None,
        transient: bool | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status
        self.request_id = request_id
        self.body = body
        self.transient = transient
        """``True``: asking again may well work (a connection that broke); ``None``: judged by the status and the code (``is_transient``)."""
        self.retry_after = retry_after
        """Seconds the server asked to wait before asking again (``Retry-After``)."""

    def __str__(self) -> str:
        parts = [self.message]
        if self.status:
            parts.append(f"HTTP {self.status}")
        if self.code:
            parts.append(self.code)
        if self.request_id:
            parts.append(f"request {self.request_id}")
        return " · ".join(parts)


def classify(error: BaseException):
    """Describe legacy inference delivery without leaking raw text or importing its caller."""
    if not isinstance(error, InferenceError):
        return None
    return error.sent, {"status": error.status} if type(error.status) is int else {}


TRANSIENT_STATUSES = frozenset({408, 409, 425, 429, 500, 502, 503, 504, 529})
TRANSIENT_CODES = frozenset(
    {
        "network",  # (the connection broke)
        "stream",  # (the answer was cut off)
        "server_error",
        "rate_limit_exceeded",
        "rate_limit_error",
        "overloaded",
        "overloaded_error",
        "api_error",
        "service_unavailable",
        "timeout",
        "throttlingException",
        "ThrottlingException",
        "serviceUnavailableException",
        "ServiceUnavailableException",
        "internalServerException",
        "InternalServerException",
        "modelStreamErrorException",
        "modelTimeoutException",
        "ModelTimeoutException",
        "modelNotReadyException",
    }
)
PERMANENT_CODES = frozenset(
    {
        "insufficient_quota",
        "billing_not_active",
        "invalid_api_key",
        "context_length_exceeded",
        "ServiceQuotaExceededException",
    }
)


def is_transient(error: BaseException) -> bool:
    """Whether asking again, a little later, may work: the connection broke, the server is busy or overloaded, an answer was cut off.
    A quota that ran out, a refused key or a request that is wrong stay wrong however often they are sent."""
    if not isinstance(error, InferenceError):
        return False
    code = error.code or ""
    if code in PERMANENT_CODES or code.startswith(("subscription_sharing_", "chatpass_")):
        return False
    if error.transient is not None:
        return error.transient
    return error.status in TRANSIENT_STATUSES or code in TRANSIENT_CODES
