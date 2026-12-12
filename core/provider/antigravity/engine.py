# --------------------------------------------------------------------------
# Info      :   Antigravity's thin native backend on shared ACP lifecycle and guarded execution.
# Author    :   WittyCode contributors
# Date      :   2026-12-12
# Guide     :   The unmodified runtime owns authentication, native tools and history.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

from core.provider.acp.session import AcpSessions
from core.provider.antigravity.account import AntigravityAccount
from core.provider.antigravity.guarded import AntigravityGuardedProfile
from core.provider.antigravity.locate import AntigravityCli
from core.provider.antigravity.models import AntigravityModels
from core.provider.antigravity.session import AntigravitySessionProfile


class AntigravityEngine(AcpSessions):
    def __init__(
        self,
        settings,
        root: Path,
        *,
        project=Path.cwd,
        locate=None,
        client_factory=None,
        cli_env=None,
    ):
        self.settings, self.root, self._project = settings, Path(root), project
        self.session_profile = AntigravitySessionProfile()
        self.cli = AntigravityCli(
            lambda: self.settings.antigravity_path,
            **({"locator": locate} if locate is not None else {}),
            env=cli_env,
            client_factory=client_factory,
        )
        self.account_service = AntigravityAccount(self.cli, lambda: self.enabled)
        self.guarded_profile = AntigravityGuardedProfile(self)
        self.models = AntigravityModels(
            self.session_profile, self._metadata_connection, project, self._set_new_draft
        )
        self.rating_stream = self.connections = self.open_url = None
        super().__init__()

    @property
    def enabled(self):
        return self.settings.antigravity_enabled

    @property
    def default_autonomy(self):
        return self.settings.antigravity_autonomy

    def client(self, project, **options):
        return self.cli.client(
            Path(project),
            http_mcp=True,
            rpc_error=self.account_service.rpc_error,
            on_result=self.account_service.observe,
            **options,
        )

    async def create_client(self, *, project=None, **handlers):
        return self.client(project or self._project(), **handlers)

    def _scratch(self):
        return str(self._project())

    async def account(self, *, refresh=False):
        if refresh and not self._closing:
            current = await self.account_service.refresh_cli()
            if current and not self._closing and self.enabled and self.cli.binary() is not None:
                await self.list_models(refresh=True)
        return self.account_service.snapshot()

    async def list_models(self, *, refresh=False):
        return await self.models.list_models(refresh=refresh)

    def model_info(self, model):
        return self.models.model_info(model)

    def model_window(self, model):
        return self.models.model_window(model)

    def _draft_marker(self, session_id):
        return self.root / "drafts" / sha256(session_id.encode("utf-8")).hexdigest()

    def _set_new_draft(self, session_id, draft):
        marker = self._draft_marker(session_id)
        if draft:
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.touch()
        else:
            marker.unlink(missing_ok=True)

    async def list_sessions(self, project, limit=None):
        rows, cursor = [], None
        async with self._metadata_connection() as client:
            while True:
                result = await client.request(
                    "session/list",
                    {"cwd": str(Path(project).resolve()), **({"cursor": cursor} if cursor else {})},
                    timeout=30,
                )
                for row in result.get("sessions", ()):
                    if self._draft_marker(row["sessionId"]).exists():
                        continue
                    updated = row.get("updatedAt")
                    stamp = (
                        datetime.fromisoformat(updated.replace("Z", "+00:00"))
                        if updated
                        else datetime.fromtimestamp(0, timezone.utc)
                    )
                    rows.append(
                        SimpleNamespace(
                            id=row["sessionId"],
                            title=row.get("title") or "",
                            modified_at=stamp,
                            created_at=None,
                            message_count=None,
                            model="",
                        )
                    )
                cursor = result.get("nextCursor")
                if not cursor or limit is not None and len(rows) >= limit:
                    break
        return rows if limit is None else rows[:limit]

    async def path_changed(self):
        self.models.invalidate()
        self.account_service.reset()
        if self.open_controllers():
            return False
        async with self._client_lock:
            client, self._client = self._client, None
        if client is not None:
            self._retired.append(client)
            await client.close()
        return True

    def stop_starting(self):
        self._closing = True

    async def close_all(self):
        self.stop_starting()
        try:
            await asyncio.gather(*(controller.close() for controller in tuple(self.controllers)))
        finally:
            self.endpoints.clear()
            try:
                await self.cli.cancel_probes()
            finally:
                await self.close_processes()
