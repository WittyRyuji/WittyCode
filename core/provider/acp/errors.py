# --------------------------------------------------------------------------
# Info      :   Structured ACP failures and presentation of existing native process errors.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Errors of the Devin engine, and how they are put into words for the user.

The JSON-RPC client is ``core.provider.acp.jsonrpc``, so what it raises are the ``EngineError`` family
(``core.provider.process_errors``); ``friendly_failure`` here words them with Devin's name.
"""

from __future__ import annotations

from core.error.base import WittyError
from core.provider.process_errors import EngineError as DevinError
from core.provider.process_errors import EngineProcessError as DevinProcessError
from core.provider.process_errors import EngineRpcError as DevinRpcError
from core.provider.process_errors import EngineTimeoutError as DevinTimeoutError


class ACPError(WittyError):
    """A native ACP failure with a registered reason and its backend identity."""


class DevinNotFoundError(DevinError):
    """No usable Devin command line was found."""

    def __init__(self, message: str = "") -> None:
        super().__init__(
            message
            or "找不到 Devin 命令行：请安装 Devin 桌面版或 Devin CLI，或在设置里指定 devin 的路径。"
        )


class DevinSignedOutError(DevinError):
    """Devin has no account to run turns with."""

    def __init__(self, message: str = "") -> None:
        super().__init__(message or "Devin 还没有登录：请先在「设置 → 账号与模型」里登录。")


def friendly_failure(error: BaseException, *, backend: str = "ACP") -> str:
    """One sentence for the user (Chinese, like the rest of the page)."""
    if isinstance(error, ACPError):
        return str(error.to_payload()["ErrorMsg"])
    if isinstance(error, (DevinNotFoundError, DevinSignedOutError)):
        return str(error)
    if isinstance(error, DevinProcessError):
        if error.closed:
            return f"与 {backend} 的连接已关闭。"
        code = f"（exit code {error.exit_code}）" if error.exit_code is not None else ""
        return f"{backend} 进程异常退出{code}。"
    if isinstance(error, DevinTimeoutError):
        return f"{backend} 没有及时响应：{error}。"
    if isinstance(error, DevinRpcError):
        return f"{backend} 报错：{error.message.strip() or error.code}"
    if isinstance(error, DevinError):
        return f"{backend} 出错：{error}"
    return f"{type(error).__name__}: {error}"


__all__ = [
    "ACPError",
    "DevinError",
    "DevinNotFoundError",
    "DevinProcessError",
    "DevinRpcError",
    "DevinSignedOutError",
    "DevinTimeoutError",
    "friendly_failure",
]
