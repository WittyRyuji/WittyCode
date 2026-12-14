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

from core.error.base import message_key
from core.extension.local_sources import ConnectionError
from core.extension.mcp import McpClient, McpError, parse_tools
from core.fingerprint import fingerprint
from core.extension.stdio import HostedServer, McpCommand

log = logging.getLogger(__name__)
MCP_WAIT_SECONDS = 20.0


class CommandSource(Protocol):
    def mcp_commands(self, project: Path) -> list[McpCommand]: ...


class McpHost:
    def __init__(
        self,
        project: Path,
        notice: Callable[[str], None],
        changed: Callable[[], None],
        *,
        present: Callable[..., str] = message_key,
    ) -> None:
        self.project, self.notice, self.changed = project, notice, changed
        self.present = present
        self.clients: list[McpClient] = []
        self._retry: tuple[McpClient, str] | None = None
        self.startup: asyncio.Task | None = None
        self._closing = False

    def begin(
        self,
        builtin: Callable[[Path, str], HostedServer | None] | None,
        connections: CommandSource | None,
        run: str,
        contracts: dict,
    ) -> None:
        if not self._closing and self.startup is None:
            self.startup = asyncio.create_task(self._start(builtin, connections, run, contracts))

    async def _start(self, builtin, connections, run, contracts) -> None:
        known = await asyncio.to_thread(builtin, self.project, run) if builtin is not None else None
        commands = [known.command] if known is not None else []
        if connections is not None:
            try:
                commands += await asyncio.to_thread(connections.mcp_commands, self.project)
            except ConnectionError:
                self.notice(self.present("session.mcp.config"))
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
            if known is not None and command is known.command:
                client.instructions, client.tools = known.instructions, list(known.tools)
                self._retry = client, known.retry_label_key
            elif cached:
                try:
                    if not isinstance(cached, dict) or not isinstance(
                        cached.get("instructions", ""), str
                    ):
                        raise McpError("mcp.cache")
                    client.tools = parse_tools(
                        client.name, cached.get("tools", []), schema_key="schema"
                    )
                    client.instructions = cached.get("instructions", "")
                except McpError:
                    self.notice(self.present("session.mcp.cache"))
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
                self.notice(self.present("session.mcp.server"))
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
        if (
            not self._closing
            and self._retry is not None
            and (self.startup is None or self.startup.done())
        ):
            client, label = self._retry
            if not client.running:
                self._retry = None
                self.notice(self.present("session.mcp.restart", label=self.present(label)))
                try:
                    await client.start()
                except McpError:
                    self.notice(self.present("session.mcp.offline", label=self.present(label)))
                self.changed()

    def retire(self) -> None:
        self._closing = True
        self._retry = None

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
