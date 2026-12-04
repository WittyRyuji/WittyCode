# --------------------------------------------------------------------------
# Info      :   Own the MCP clients, contract cache and startup/teardown of one execution session.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Opening this host does not start a model. Only trusted built-in memory may advertise its local annotations before handshake.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from core.extension.local_sources import ConnectionError
from core.extension.mcp import McpClient, McpError, McpTool, parse_tools
from core.fingerprint import fingerprint
from core.memory.launch import MemoryLaunch, McpCommand

log = logging.getLogger(__name__)
MCP_WAIT_SECONDS = 20.0


class CommandSource(Protocol):
    def mcp_commands(self, project: Path) -> list[McpCommand]: ...


class McpHost:
    def __init__(
        self, project: Path, notice: Callable[[str], None], changed: Callable[[], None]
    ) -> None:
        self.project, self.notice, self.changed = project, notice, changed
        self.clients: list[McpClient] = []
        self._restarted: set[str] = set()
        self.startup: asyncio.Task | None = None
        self._closing = False

    def begin(
        self,
        memory: MemoryLaunch | None,
        connections: CommandSource | None,
        run: str,
        contracts: dict,
    ) -> None:
        if not self._closing and self.startup is None:
            self.startup = asyncio.create_task(self._start(memory, connections, run, contracts))

    async def _start(self, memory, connections, run, contracts) -> None:
        from core.memory.server import INSTRUCTIONS, SERVER_NAME, TOOLS

        builtin = (
            await asyncio.to_thread(memory.server_for, "chatgpt", self.project, run)
            if memory is not None
            else None
        )
        commands = [builtin] if builtin is not None else []
        if connections is not None:
            try:
                commands += await asyncio.to_thread(connections.mcp_commands, self.project)
            except ConnectionError:
                self.notice(
                    "第三方 MCP 配置未就绪，已暂时跳过；模型会话仍可继续。请检查 Connections 的定义和环境变量。"
                )
        if self._closing:
            return
        launches = []
        for command in commands:
            client = McpClient(
                command.name, command.command, command.args, command.env, cwd=str(self.project)
            )
            client.trusted_annotations = getattr(command, "trusted_annotations", False)
            key = fingerprint([command.name, command.command, command.args, command.env])
            cached = contracts.get(key, {})
            if client.trusted_annotations and command.name == SERVER_NAME:
                client.instructions = INSTRUCTIONS
                client.tools = [
                    McpTool(
                        SERVER_NAME,
                        tool["name"],
                        tool["description"],
                        tool["inputSchema"],
                        tool["annotations"],
                    )
                    for tool in TOOLS
                ]
            elif cached:
                try:
                    if not isinstance(cached, dict) or not isinstance(
                        cached.get("instructions", ""), str
                    ):
                        raise McpError("invalid cached contract")
                    client.tools = parse_tools(
                        client.name, cached.get("tools", []), schema_key="schema"
                    )
                    client.instructions = cached.get("instructions", "")
                except McpError:
                    self.notice("已忽略损坏的 MCP 声明缓存，正在重新读取；会话仍可继续。")
            self.clients.append(client)
            launches.append((client, key))

        async def start(client: McpClient, key: str) -> None:
            try:
                await client.start()
                contracts[key] = {
                    "instructions": client.instructions,
                    "tools": [
                        {
                            "name": t.name,
                            "description": t.description,
                            "schema": t.input_schema,
                            "annotations": t.annotations,
                        }
                        for t in client.tools
                    ],
                }
            except McpError:
                log.warning("a tool server could not be started for a conversation")
                self.notice("工具服务器未能启动，相关调用会返回不可用；不会静默移除已知工具。")
                self.changed()
            if self._closing:
                await client.close()

        await asyncio.gather(*(start(client, key) for client, key in launches))

    @property
    def missing_contracts(self) -> bool:
        return (
            self.startup is not None
            and not self.startup.done()
            and (not self.clients or any(not client.tools for client in self.clients))
        )

    async def prepare(self) -> None:
        if self._closing:
            return
        if self.startup is not None and not self.startup.done():
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(asyncio.shield(self.startup), MCP_WAIT_SECONDS)
        if not self._closing and (self.startup is None or self.startup.done()):
            for client in self.clients:
                if (
                    client.name == "wittycode-memory"
                    and not client.running
                    and client.name not in self._restarted
                ):
                    self._restarted.add(client.name)
                    self.notice("共享记忆连接已断开，正在尝试重启一次；工具声明保持不变。")
                    try:
                        await client.start()
                    except McpError:
                        self.notice("共享记忆重启失败，本会话的记忆工具暂不可用。")
                    self.changed()

    def retire(self) -> None:
        self._closing = True

    async def close(self) -> None:
        self.retire()
        if self.startup is not None and not self.startup.done():
            self.startup.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self.startup
        for client in self.clients:
            with contextlib.suppress(Exception):
                await client.close()
        self.clients.clear()
