# --------------------------------------------------------------------------
# Info      :   Devin CLI configuration for the shared guarded ACP runner.
# Author    :   WittyCode contributors
# Date      :   2026-12-11
# Guide     :   The caller supplies bridge policy; this profile owns Devin's launch files.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import json
import os
from dataclasses import replace
from pathlib import Path
from typing import Any

from core.provider.acp.guarded import AcpGuardedRunner
from core.provider.acp.errors import ACPError
from core.provider.contracts import GuardedState


class DevinGuardedProfile:
    missing_session_codes = (-32016,)
    mode = "accept-edits"
    project_directory = False
    summary_args = ("--agent-type", "summarizer")

    def configuration(self, *, tool_free: bool = False) -> dict[str, Any]:
        permissions = {"ask": ["*"]}
        if tool_free:
            permissions["deny"] = ["*"]
        return {
            "permission_mode": self.mode,
            "permissions": permissions,
            "read_config_from": dict.fromkeys(
                (
                    "agents_standard",
                    "cursor",
                    "windsurf",
                    "claude",
                    "copilot",
                    "codex",
                    "kiro",
                    "opencode",
                    "zed",
                    "cloud",
                ),
                False,
            ),
        }

    def __init__(self, engine) -> None:
        self.engine = engine
        self.session_profile = engine.session_profile

    def create_runner(self, state: GuardedState) -> AcpGuardedRunner:
        return AcpGuardedRunner(state)

    @property
    def environment(self) -> dict[str, str]:
        return dict(self.engine.cli.env or os.environ)

    @property
    def account(self) -> str | None:
        return self.engine.account_service.snapshot().get(self.session_profile.account_field)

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
        await self.engine.account_service.ensure_signed_in()
        binary = await self.engine.cli.binary()
        if binary is None:
            raise ACPError("acp.cli.missing", backend=self.session_profile.source.id, sent="no")
        local = root / ".devin"
        config_path = root / "config.json"
        if any(
            path.resolve(strict=False) != path
            for path in (root, local, config_path, local / "config.local.json")
        ):
            raise ACPError(
                "acp.session.config_path", backend=self.session_profile.source.id, sent="no"
            )
        local.mkdir(parents=True, exist_ok=True)
        config_path.write_text(json.dumps(configuration), encoding="utf-8")
        (local / "config.local.json").write_text(json.dumps(configuration), encoding="utf-8")
        binary = replace(binary, command=tuple(binary.argv("--config", str(config_path))))
        if self.engine.closing:
            raise ACPError("acp.session.closing", backend=self.session_profile.source.id, sent="no")
        options = {"acp_args": acp_args} if acp_args else {}
        return self.engine.client(
            binary, backend="devin", env=environment, cwd=root, **options, **handlers
        )
