# --------------------------------------------------------------------------
# Info      :   Compose the Antigravity backend with an owned offline stdio peer.
# Author    :   WittyCode contributors
# Date      :   2026-12-12
# Guide     :   Data stays under the caller's managed temporary directory.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from dataclasses import replace
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace

from core.provider.acp.ordered import OrderedRpcClient
from core.provider.antigravity.engine import AntigravityEngine


FAKE = Path(__file__).with_name("fake_agy.py")


def make_engine(tmp_path, **environment):
    project = tmp_path / "project"
    project.mkdir(exist_ok=True)
    home = tmp_path / "agy-peer"
    clients = []
    settings = SimpleNamespace(
        antigravity_enabled=True, antigravity_path=sys.executable, antigravity_autonomy="code"
    )

    def client(argv, **options):
        result = OrderedRpcClient(argv, **options)
        clients.append(result)
        return result

    engine = AntigravityEngine(
        settings,
        tmp_path / "witty-agy",
        project=lambda: project,
        client_factory=client,
        cli_env={**os.environ, "FAKE_AGY_HOME": str(home), **environment},
    )
    command = engine.cli.command
    engine.cli.command = lambda: [*argv, str(FAKE)] if (argv := command()) else []
    return SimpleNamespace(
        engine=engine, clients=clients, project=project, home=home, settings=settings
    )


def synthetic_steering(engine, *, declared=True):
    """Exercise an explicit test-only extension; agy 1.5.28 advertises no steering field."""
    profile = engine.session_profile
    extensions = replace(profile.extensions, steer_capability=("_meta", "test.invalid/steering"))
    engine.session_profile = replace(profile, extensions=extensions)
    engine.models.profile = engine.guarded_profile.session_profile = engine.session_profile
    engine.cli.env = {
        **(os.environ if engine.cli.env is None else engine.cli.env),
        "FAKE_AGY_DECLARE_STEERING": "1" if declared else "0",
    }


def received(harness):
    path = harness.home / "received.jsonl"
    return (
        [json.loads(line) for line in path.read_text("utf-8").splitlines()] if path.exists() else []
    )
