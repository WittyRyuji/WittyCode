# --------------------------------------------------------------------------
# Info      :   Handle desktop extension settings, connector accounts and scoped rules.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Read-only listing never grants trust. Installation, updates and credential actions use explicit commands.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from collections.abc import Callable

from core.extension.hooks import Hooks
from core.extension.local_sources import ConnectionError
from core.extension import customization, skills
from core.extension.connections import ConnectionStore
from core.extension.connector_auth import ConnectorStore
from core.extension.plugin_http import PluginError
from core.extension.skill_marketplace import SkillMarketplace
from desktop.ui.service.platform import AppError
from workspace.project import Workspace, normalize_folder


class ExtensionPanel:
    def __init__(
        self,
        workspace: Workspace,
        profile_root: Path,
        open_url: Callable,
        connections: ConnectionStore,
        connectors: ConnectorStore,
        marketplace: SkillMarketplace,
        hooks: Hooks,
        *,
        session_project: Callable[[str], str],
    ):
        self._session_project = session_project
        self.workspace = workspace
        self.profile_root = profile_root
        self.open_url = open_url
        self.connections = connections
        self.connectors = connectors
        self.marketplace = marketplace
        self.hooks = hooks
        self.commands = {
            "customization.read": self.customization_read,
            "customization.save": self.customization_save,
            "connectors.list": self.connectors_list,
            "connectors.configure": self.connectors_configure,
            "connectors.login": self.connectors_login,
            "connectors.cancel": self.connectors_cancel,
            "connectors.disconnect": self.connectors_disconnect,
            "marketplace.list": self.marketplace_list,
            "marketplace.preview": self.marketplace_preview,
            "marketplace.install": self.marketplace_install,
            "marketplace.cancel": self.marketplace_cancel,
            "connections.addMcp": self.connections_addMcp,
            "connections.list": self.connections_list,
            "connections.preview": self.connections_preview,
            "connections.import": self.connections_import,
            "connections.update": self.connections_update,
            "connections.test": self.connections_test,
            "skills.list": self.list_skills,
        }

    async def list_skills(self, params: dict[str, Any]) -> dict:
        project = (
            self._session_project(params["id"]) if params.get("id") else params.get("projectId")
        )
        root = str(project or self.workspace.recent or Path.home())
        return {
            "items": await asyncio.to_thread(skills.listing, root, connections=self.connections)
        }

    async def close(self) -> None:
        for flow in list(self.connectors.flows.values()):
            flow.cancel()
        await asyncio.to_thread(self.marketplace.close)

    def _connection_project(self, params: dict[str, Any]) -> str:
        project = params.get("projectId", "")
        if not isinstance(project, str):
            raise AppError("项目路径不合法。")
        if not project:
            return ""
        folder = normalize_folder(project)
        if not self.workspace.contains(folder):
            raise AppError("请先把这个文件夹添加为项目。")
        return folder

    def _rules_path(self, params: dict[str, Any]) -> Path:
        project = self._connection_project(params)
        return (
            Path(project) / "AGENTS.md"
            if project
            else customization.global_rules_path(self.profile_root)
        )

    async def customization_read(self, params: dict[str, Any]) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(customization.read_rules, self._rules_path(params))
        except (OSError, customization.RulesError) as error:
            raise AppError(
                str(error)
                if isinstance(error, customization.RulesError)
                else "规则文件不可读，请检查权限。"
            ) from error

    async def customization_save(self, params: dict[str, Any]) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(
                customization.save_rules,
                self._rules_path(params),
                params.get("text"),
                params.get("revision"),
            )
        except (OSError, customization.RulesError) as error:
            raise AppError(
                str(error)
                if isinstance(error, customization.RulesError)
                else "规则文件未保存，请检查权限。"
            ) from error

    async def connectors_list(self, params: dict[str, Any]) -> list:
        try:
            return await asyncio.to_thread(self.connectors.views)
        except PluginError as error:
            raise AppError(str(error)) from error

    async def connectors_configure(self, params: dict[str, Any]) -> list:
        try:
            if isinstance(params.get("config"), dict) and params["config"].get("enabled") is False:
                self.connectors.cancel(params.get("provider"))
            return await asyncio.to_thread(
                self.connectors.configure, params.get("provider"), params.get("config")
            )
        except PluginError as error:
            raise AppError(str(error)) from error

    async def connectors_login(self, params: dict[str, Any]) -> list:
        try:
            return await self.connectors.login(params.get("provider"), self.open_url)
        except PluginError as error:
            raise AppError(str(error)) from error

    async def connectors_cancel(self, params: dict[str, Any]) -> list:
        try:
            self.connectors.cancel(params.get("provider"))
            return self.connectors.views()
        except PluginError as error:
            raise AppError(str(error)) from error

    async def connectors_disconnect(self, params: dict[str, Any]) -> list:
        try:
            self.connectors.cancel(params.get("provider"))
            return await asyncio.to_thread(self.connectors.disconnect, params.get("provider"))
        except PluginError as error:
            raise AppError(str(error)) from error

    async def marketplace_list(self, params: dict[str, Any]) -> dict:
        try:
            return await self.marketplace.catalog(
                params.get("source"), refresh=params.get("refresh") is True
            )
        except PluginError as error:
            raise AppError(str(error)) from error

    async def marketplace_preview(self, params: dict[str, Any]) -> dict:
        try:
            return await self.marketplace.preview(params.get("source"), params.get("name"))
        except PluginError as error:
            raise AppError(str(error)) from error

    async def marketplace_install(self, params: dict[str, Any]) -> dict:
        try:
            return await asyncio.to_thread(
                self.marketplace.install,
                params.get("preview"),
                confirmed=params.get("confirmed") is True,
            )
        except (PluginError, ConnectionError) as error:
            raise AppError(str(error)) from error

    async def marketplace_cancel(self, params: dict[str, Any]) -> dict:
        return await asyncio.to_thread(self.marketplace.cancel, params.get("preview"))

    async def connections_addMcp(self, params: dict[str, Any]) -> dict:
        try:
            return await asyncio.to_thread(
                self.connections.add_mcp,
                params.get("name", ""),
                params.get("configText"),
                self._connection_project(params),
                confirmed=params.get("confirmed") is True,
            )
        except ConnectionError as error:
            raise AppError(str(error)) from error

    async def connections_list(self, params: dict[str, Any]) -> dict[str, Any]:
        try:
            scan = await asyncio.to_thread(self.connections.scan, self._connection_project(params))
            return {**scan, "builtinHooks": self.hooks.builtin_prompt_hooks()}
        except ConnectionError as error:
            raise AppError(str(error)) from error

    async def connections_preview(self, params: dict[str, Any]) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(
                self.connections.preview, params.get("path", ""), self._connection_project(params)
            )
        except ConnectionError as error:
            raise AppError(str(error)) from error

    async def connections_import(self, params: dict[str, Any]) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(
                self.connections.commit, params.get("preview"), params.get("confirmed")
            )
        except ConnectionError as error:
            raise AppError(str(error)) from error

    async def connections_update(self, params: dict[str, Any]) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(
                self.connections.update,
                params.get("id"),
                enabled=params.get("enabled"),
                config=params.get("config"),
                confirmed=params.get("confirmed") is True,
                project=self._connection_project(params),
            )
        except ConnectionError as error:
            raise AppError(str(error)) from error

    async def connections_test(self, params: dict[str, Any]) -> dict[str, Any]:
        try:
            return await self.connections.test(params.get("id"), self._connection_project(params))
        except ConnectionError as error:
            raise AppError(str(error)) from error
