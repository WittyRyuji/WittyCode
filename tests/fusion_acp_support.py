# --------------------------------------------------------------------------
# Info      :   A Devin account whose guarded Fusion processes use a local scripted ACP + real MCP…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-16
# Guide     :   Imported by tests only; product code never imports it.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""A Devin account whose guarded Fusion processes use a local scripted ACP + real MCP bridge."""

from __future__ import annotations

import sys
from pathlib import Path

from core.provider.acp.ordered import OrderedRpcClient
from tests.devin_support import make_engine


def make_guarded_engine(tmp_path, *, main_release=None, **options):
    harness = make_engine(tmp_path, **options)
    ordinary = harness.engine.client

    def factory(binary, **handlers):
        env, cwd = handlers.pop("env", None), handlers.pop("cwd", None)
        if "--config" not in binary.command:
            return ordinary(binary, **handlers)
        env = dict(env or {})
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
        env["FAKE_DEVIN_HOME"] = str(tmp_path / "guarded" / Path(cwd).name)
        if main_release is not None:
            env["FAKE_FUSION_MAIN_RELEASE"] = str(main_release)
        config = binary.command[binary.command.index("--config") + 1]
        argv = [
            sys.executable,
            "-m",
            "tests.fake_fusion_acp",
            "--config",
            config,
            *handlers.pop("acp_args", ()),
        ]
        client = OrderedRpcClient(argv, env=env, cwd=cwd, **handlers)
        harness.clients.append(client)
        return client

    harness.engine.client = factory
    return harness
