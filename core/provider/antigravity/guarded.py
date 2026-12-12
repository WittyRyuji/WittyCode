# --------------------------------------------------------------------------
# Info      :   Antigravity launch differences for the shared guarded ACP runner.
# Author    :   WittyCode contributors
# Date      :   2026-12-12
# Guide     :   Use the project cwd and inherited environment; never write native role or credential files.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import os

from core.provider.acp.guarded import AcpGuardedRunner
from core.provider.acp.errors import ACPError


class AntigravityGuardedProfile:
    missing_session_codes = ()
    mode = "default"
    project_directory = True
    summary_args = ()

    def __init__(self, engine) -> None:
        self.engine = engine
        self.session_profile = engine.session_profile

    def configuration(self, *, tool_free=False):
        return {}

    def create_runner(self, state):
        return AcpGuardedRunner(state)

    @property
    def environment(self):
        return dict(os.environ if self.engine.cli.env is None else self.engine.cli.env)

    @property
    def account(self):
        return None

    async def create_client(
        self, root, environment, configuration, *, cwd=None, acp_args=(), **handlers
    ):
        if self.engine.closing:
            raise ACPError("acp.session.closing", backend=self.session_profile.source.id, sent="no")
        return self.engine.client(
            cwd or root, environment=environment, acp_args=acp_args, **handlers
        )
