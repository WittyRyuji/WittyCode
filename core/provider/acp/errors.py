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


class ACPRpcError(ACPError):
    """Keep JSON-RPC fields for the peer, never in the error payload or exception text."""

    def __init__(self, rpc_code: int, message: str, data: object = None, *, backend: str = ""):
        super().__init__("acp.rpc.failed", backend=backend)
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
    def __init__(self, *, backend: str):
        super().__init__("acp.request.timeout", backend=backend)


def friendly_failure(error: BaseException, *, backend: str = "ACP", translate=None) -> str:
    if isinstance(error, ACPProcessError):
        if error.closed:
            return f"与 {backend} 的连接已关闭。"
        code = f"（exit code {error.exit_code}）" if error.exit_code is not None else ""
        return f"{backend} 进程异常退出{code}。"
    if isinstance(error, ACPTimeoutError):
        return f"{backend} 没有及时响应。"
    if isinstance(error, ACPRpcError):
        return f"{backend} 报错：{error.message.strip() or error.rpc_code}"
    if isinstance(error, ACPError):
        if error.reason == "acp.cli.missing":
            return f"找不到 {backend} 命令行：请安装 CLI 或在设置里指定路径。"
        if error.reason == "acp.auth.required":
            if error.backend == "factory":
                return "Factory CLI 尚未登录，请先在终端运行 droid 登录。"
            if error.backend == "devin":
                return "Devin 还没有登录：请先在「设置 → 账号与模型」里登录。"
        return str(error.to_payload(translate)["ErrorMsg"])
    return f"{type(error).__name__}: {error}"
