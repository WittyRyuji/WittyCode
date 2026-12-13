# --------------------------------------------------------------------------
# Info      :   Dispatch only named desktop service commands to their registered owners.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   The bridge translates domain refusals; it never opens a session or retries a failed operation.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from core.provider.sources import OWN_ENGINE
from core.session.record.history import HistoryUnavailable
from core.session.input.delivery import InputRefused
from core.session.binding.engines import EngineUnavailable
from core.session.input.messages import DeliveryUncertain
from core.session.binding.registry import ResumeError
from core.session.binding.switch_intent import SelectionError
from desktop.ui.service.platform import AppError
from workspace.project import ProjectError

Command = Callable[[dict[str, Any]], Awaitable[Any]]


class CommandBridge:
    def __init__(self, *tables: Mapping[str, Command], closing: Callable[[], bool]):
        self._commands: dict[str, Command] = {}
        self._closing = closing
        for table in tables:
            for name, command in table.items():
                if name in self._commands:
                    raise ValueError(f"Duplicate desktop command: {name}")
                self._commands[name] = command

    @property
    def names(self) -> frozenset[str]:
        return frozenset(self._commands)

    async def call(self, name: str, params: Mapping[str, Any] | None = None) -> Any:
        handler = self._commands.get(name)
        if handler is None:
            raise AppError(f"没有这个操作：{name}")
        if params is not None and not isinstance(params, Mapping):
            raise AppError("操作参数必须是对象。")
        try:
            return await handler(dict(params or {}))
        except EngineUnavailable as error:
            raise AppError(
                "应用正在退出，未打开会话。"
                if self._closing()
                else {
                    "devin": "没有找到 Devin 命令行：先在「设置 → 账号与模型」里安装并登录。",
                    "factory": "这个版本未提供 Factory CLI 兼容。",
                    OWN_ENGINE: "WittyCode 自己的代理循环在这个版本里不可用。",
                }.get(str(error), "所选引擎不可用。")
            ) from error
        except (
            ProjectError,
            SelectionError,
            InputRefused,
            DeliveryUncertain,
            ResumeError,
            HistoryUnavailable,
        ) as error:
            raise AppError(str(error)) from error
