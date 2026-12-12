# --------------------------------------------------------------------------
# Info      :   Factory's native ACP launch profile for persistent guarded sessions.
# Author    :   WittyCode contributors
# Date      :   2026-12-11
# Guide     :   Factory owns authentication; MCP servers are supplied through session/new or load.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from core.provider.acp.guarded import AcpGuardedRunner
from core.provider.acp.errors import ACPError
from core.provider.contracts import GuardedState


class FactoryGuardedProfile:
    missing_session_codes = ()
    mode = "normal"
    project_directory = True
    summary_args = ()

    def configuration(self, *, tool_free: bool = False) -> dict[str, Any]:
        return {}

    def __init__(self, engine) -> None:
        self.engine = engine
        self.session_profile = engine.session_profile

    def create_runner(self, state: GuardedState) -> AcpGuardedRunner:
        return AcpGuardedRunner(state)

    @property
    def environment(self) -> dict[str, str]:
        return dict(os.environ)

    @property
    def account(self) -> str | None:
        return None

    async def create_client(
        self,
        root: Path,
        environment: dict[str, str],
        configuration: dict[str, Any],
        *,
        acp_args: tuple[str, ...] = (),
        cwd: Path | None = None,
        **handlers: Any,
    ):
        root.mkdir(parents=True, exist_ok=True)
        if self.engine.closing:
            raise ACPError("acp.session.closing", backend=self.session_profile.source.id, sent="no")
        return self.engine.client(str(cwd or root), env=environment, **handlers)
