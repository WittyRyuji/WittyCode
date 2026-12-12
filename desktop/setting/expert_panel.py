# --------------------------------------------------------------------------
# Info      :   Adapt the desktop expert settings commands to a profile-bound Fusion catalog.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Projection and error messages live here; role validation, immutable versions and I/O do not.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from core.fusion.catalog.expert_catalog import (
    CatalogSource,
    ExpertCatalogError,
    ExpertConflictError,
    ExpertStorageError,
    ExpertSummary,
    ProtectedExpertError,
    UnknownExpertError,
    WORK_TYPES,
    WORK_TYPE_LABELS,
)
from desktop.ui.service.platform import AppError


class ExpertPanel:
    def __init__(self, source: CatalogSource) -> None:
        self.source = source
        self.commands = {
            "experts.list": self.list,
            "experts.get": self.get,
            "experts.create": self.create,
            "experts.update": self.update,
            "experts.setEnabled": self.set_enabled,
            "experts.delete": self.delete,
        }

    @staticmethod
    def _expert_json(summary: ExpertSummary) -> dict[str, Any]:
        return {
            "stableId": summary.stable_id,
            "name": summary.name,
            "workType": summary.work_type,
            "tags": list(summary.tags),
            "enabled": summary.enabled,
            "version": summary.version,
            "mdPath": summary.md_path,
            "contentHash": summary.content_hash,
            "bodyTokens": summary.body_tokens,
            "role": summary.role,
            "created": summary.created,
            "updated": summary.updated,
            "builtin": summary.builtin,
        }

    def _experts_view(self) -> dict[str, Any]:
        snapshot = self.source.open().snapshot()
        return {
            "revision": snapshot.revision,
            "experts": [self._expert_json(entry) for entry in snapshot.entries],
            "workTypes": [
                {"id": work_type, "label": WORK_TYPE_LABELS[work_type]} for work_type in WORK_TYPES
            ],
        }

    @staticmethod
    def _expert_error(error: Exception) -> AppError:
        if isinstance(error, ExpertConflictError):
            return AppError("这个专家已有新版本，本次未保存。请刷新后再编辑。")
        if isinstance(error, ProtectedExpertError):
            return AppError("内置专家标识受保护，可修改显示名、描述、角色提示词和工具。")
        if isinstance(error, UnknownExpertError):
            return AppError("没有找到这个专家，可能已经在别处被删除。")
        if isinstance(error, ExpertStorageError):
            return AppError("专家目录无法安全读写，本次更改没有保存。")
        return AppError(f"专家设置不合法：{error}")

    async def _experts_call(self, operation: Callable[[], Any]) -> dict[str, Any]:
        try:
            await asyncio.to_thread(operation)
        except (ExpertCatalogError, ValueError) as error:
            raise self._expert_error(error) from error
        return await asyncio.to_thread(self._experts_view)

    async def list(self, params: dict[str, Any]) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(self._experts_view)
        except (ExpertCatalogError, ValueError) as error:
            raise self._expert_error(error) from error

    async def get(self, params: dict[str, Any]) -> dict[str, Any]:
        stable_id = params.get("stableId")
        if not isinstance(stable_id, str) or not stable_id.strip():
            raise AppError("专家标识不合法。")

        def read() -> dict[str, Any]:
            summary = self.source.open().get(stable_id)
            if summary is None:
                raise UnknownExpertError("No visible expert matches this stable id.")
            resolved = self.source.open().resolve_version(summary.stable_id, summary.version)
            return {
                "expert": self._expert_json(resolved.summary),
                "markdown": resolved.markdown,
                "description": resolved.identity.description,
                "body": resolved.identity.editable_body,
                "tools": sorted(resolved.identity.tools),
            }

        try:
            return await asyncio.to_thread(read)
        except (ExpertCatalogError, ValueError) as error:
            raise self._expert_error(error) from error

    async def create(self, params: dict[str, Any]) -> dict[str, Any]:
        required = ("stableId", "name", "workType", "markdown")
        if any(not isinstance(params.get(key), str) for key in required) or not isinstance(
            params.get("enabled", True), bool
        ):
            raise AppError("专家设置不合法。")
        tags = params.get("tags", "")
        if not isinstance(tags, (str, list)) or (
            isinstance(tags, list) and not all(isinstance(item, str) for item in tags)
        ):
            raise AppError("专家标签不合法。")
        return await self._experts_call(
            lambda: self.source.open().create(
                stable_id=params["stableId"],
                name=params["name"],
                work_type=params["workType"],
                markdown=params["markdown"],
                tags=tags,
                enabled=params.get("enabled", True),
            )
        )

    async def update(self, params: dict[str, Any]) -> dict[str, Any]:
        stable_id = params.get("stableId")
        if not isinstance(stable_id, str) or not stable_id.strip():
            raise AppError("专家标识不合法。")
        allowed = {"stableId", "name", "workType", "tags", "enabled", "markdown", "expectedVersion"}
        if set(params) - allowed:
            raise AppError("专家设置不合法。")
        edits: dict[str, Any] = {}
        if "expectedVersion" in params:
            if type(params["expectedVersion"]) is not int or params["expectedVersion"] < 0:
                raise AppError("专家版本不合法。")
            edits["expected_version"] = params["expectedVersion"]
        for key in ("name", "workType", "markdown"):
            if key in params:
                if not isinstance(params[key], str):
                    raise AppError("专家设置不合法。")
                edits[{"workType": "work_type"}.get(key, key)] = params[key]
        if "tags" in params:
            tags = params["tags"]
            if not isinstance(tags, (str, list)) or (
                isinstance(tags, list) and not all(isinstance(item, str) for item in tags)
            ):
                raise AppError("专家标签不合法。")
            edits["tags"] = tags
        if "enabled" in params:
            if not isinstance(params["enabled"], bool):
                raise AppError("专家设置不合法。")
            edits["enabled"] = params["enabled"]
        return await self._experts_call(lambda: self.source.open().update(stable_id, **edits))

    async def set_enabled(self, params: dict[str, Any]) -> dict[str, Any]:
        stable_id, enabled = params.get("stableId"), params.get("enabled")
        if not isinstance(stable_id, str) or not stable_id.strip() or not isinstance(enabled, bool):
            raise AppError("专家启停设置不合法。")
        return await self._experts_call(lambda: self.source.open().set_enabled(stable_id, enabled))

    async def delete(self, params: dict[str, Any]) -> dict[str, Any]:
        stable_id = params.get("stableId")
        if not isinstance(stable_id, str) or not stable_id.strip():
            raise AppError("专家标识不合法。")
        return await self._experts_call(lambda: self.source.open().delete(stable_id))
