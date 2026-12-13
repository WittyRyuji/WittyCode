# --------------------------------------------------------------------------
# Info      :   Structured ACP failures and presentation of existing native process errors.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Transport facts belong to ACP; the wire error number is not the UI status code."""

from __future__ import annotations

from core.error.base import Sent, WittyError


class ACPError(WittyError):
    """A native ACP failure with a registered reason and its backend identity."""

    def __init__(
        self, reason: str, *, backend: str, sent: Sent = "unknown", params=None, detail=None
    ):
        super().__init__(reason, backend=backend, sent=sent, params=params, detail=detail)


class ACPRpcError(ACPError):
    """Keep JSON-RPC fields for the peer, never in the error payload or exception text."""

    def __init__(
        self,
        rpc_code: int,
        message: str,
        data: object = None,
        *,
        backend: str,
        sent: Sent = "unknown",
    ):
        # Invalid request, unknown method and invalid parameters reject dispatch. A later
        # error on an already admitted Factory turn cannot undo that admission.
        if sent == "unknown" and rpc_code in (-32600, -32601, -32602):
            sent = "no"
        super().__init__("acp.rpc.failed", backend=backend, sent=sent)
        self.rpc_code, self.message, self.data = rpc_code, message, data


class ACPProcessError(ACPError):
    def __init__(
        self,
        *,
        backend: str,
        exit_code: int | None = None,
        closed: bool = False,
        sent: Sent = "unknown",
    ):
        super().__init__(
            "acp.connection.closed" if closed else "acp.connection.failed",
            backend=backend,
            sent=sent,
            detail={"exit_code": exit_code},
        )
        self.exit_code, self.closed = exit_code, closed


class ACPTimeoutError(ACPError, TimeoutError):
    def __init__(self, *, backend: str, sent: Sent = "unknown"):
        super().__init__("acp.request.timeout", backend=backend, sent=sent)


def classify(error: BaseException, *, backend: str) -> WittyError:
    if isinstance(error, WittyError):
        return error
    if isinstance(error, TimeoutError):
        return ACPTimeoutError(backend=backend)
    return ACPError("acp.internal", backend=backend)


def friendly_failure(error: BaseException, *, backend: str, name: str = "", translate=None) -> str:
    failure = classify(error, backend=backend)
    text = f"{name or backend} [{failure.code}] {failure.to_payload(translate)['ErrorMsg']}"
    if failure.reason == "acp.connection.failed" and "exit_code" in failure.detail:
        code = failure.detail["exit_code"]
        diagnostic = (
            translate("acp.exit_code", exit_code=code) if translate else f"exit_code={code}"
        )
        return f"{text} ({diagnostic})"
    return text
