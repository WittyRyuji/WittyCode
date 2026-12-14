# --------------------------------------------------------------------------
# Info      :   Explicit offline profiles; a newly registered backend without a peer is a contract…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-25
# Guide     :   Imported by tests only; product code never imports it.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Explicit offline profiles; a newly registered backend without a peer is a contract failure, not a skip."""

from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import sys
import urllib.request

from core.provider.acp.ordered import OrderedRpcClient
from core.provider.common.http import HttpClient
from core.provider.factory.engine import FactoryEngine
from core.provider.antigravity.engine import AntigravityEngine
from types import SimpleNamespace
from core.provider.sources import BACKENDS
from core.provider.api.transport import ApiTransport
from core.provider.api.account import ApiAccount
from tests.antigravity_support import synthetic_steering
from tests.app_support import ready_core
from tests.chatgpt_support import make_engine
from tests.fake_responses import DEFAULT_MODELS, FakeResponses
from tests.fakes import until
from tests.fusion_acp_support import make_guarded_engine
from tests.llm_support import FakeApi
from tests.test_app_api import chunk

RUNNERS = tuple(b.fusion_backend for b in BACKENDS)
PROFILES = {
    "plan": ("gpt-6.1-terra", "low"),
    "api": ("deepseek-v4.1-flash", "low"),
    "grok": ("grok-4.7", "low"),
    "devin": ("swe-2-high", "medium"),
    "factory": ("demo-wire", "low"),
    "antigravity": ("test-gemini", "low"),
}


def api_call(arguments, name="delegate_tasks", call_id="matrix_delegate"):
    return [
        chunk(
            {
                "tool_calls": [
                    {
                        "index": 0,
                        "id": call_id,
                        "type": "function",
                        "function": {"name": name, "arguments": json.dumps(arguments)},
                    }
                ]
            },
            finish="tool_calls",
        ),
        "[DONE]",
    ]


def factory_peer(tmp_path, monkeypatch):
    root = tmp_path / "factory-peer"
    root.mkdir()

    def client(project, *, acp_args, **handlers):
        env = dict(handlers.pop("env", os.environ))
        env.update(
            FAKE_DEVIN_HOME=env.get("FAKE_DEVIN_HOME") or str(root / Path(project).name),
            FAKE_FACTORY_RECORDS=str(root),
            PYTHONPATH=str(Path(__file__).resolve().parents[1]),
        )
        return OrderedRpcClient(
            [sys.executable, "-m", "tests.fake_fusion_factory", *acp_args],
            cwd=project,
            env=env,
            **handlers,
        )

    return private_peer_home(
        FactoryEngine(
            None,
            tmp_path / "factory-index",
            client_factory=client,
            locate=lambda _: sys.executable,
        ),
        root,
    )


def private_peer_home(engine, folder):
    create = engine.guarded_profile.create_client

    async def private(root, environment, configuration, **options):
        return await create(
            root,
            {**environment, "FAKE_DEVIN_HOME": str(folder / root.name)},
            configuration,
            **options,
        )

    engine.guarded_profile.create_client = private
    return engine


def antigravity_peer(tmp_path, *, steering=False):
    root = tmp_path / "antigravity-peer"
    root.mkdir()

    def client(argv, **options):
        env = dict(options.pop("env", None) or os.environ)
        env.update(
            FAKE_DEVIN_HOME=env.get("FAKE_DEVIN_HOME") or str(root / "metadata"),
            FAKE_FACTORY_RECORDS=str(root),
            PYTHONPATH=str(Path(__file__).resolve().parents[1]),
        )
        return OrderedRpcClient([sys.executable, "-m", "tests.fake_fusion_agy"], env=env, **options)

    settings = SimpleNamespace(
        antigravity_enabled=True, antigravity_path=sys.executable, antigravity_autonomy="code"
    )
    engine = AntigravityEngine(
        settings,
        tmp_path / "antigravity-index",
        project=lambda: tmp_path / "proj",
        client_factory=client,
    )
    if steering:
        synthetic_steering(engine)
    return private_peer_home(engine, root)


@asynccontextmanager
async def peers(tmp_path, monkeypatch, *, agy_steering=False, subscription=None):
    terra = {**DEFAULT_MODELS[0], "slug": PROFILES["plan"][0], "display_name": "Terra 6.1"}
    with FakeResponses(models=[*DEFAULT_MODELS, terra]) as plan, FakeApi() as api:
        profile = tmp_path / "models.json"
        profile.write_text(
            json.dumps(
                {
                    "customModels": [
                        {
                            "model": PROFILES["api"][0],
                            "displayName": "DS 4.1 Flash",
                            "baseUrl": api.base_url,
                            "apiKey": "${MATRIX_TEST_KEY}",
                            "provider": "generic-chat-completion-api",
                            "reasoningEffort": "medium",
                            "maxContextLimit": 64000,
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        providers = ApiAccount(
            models_file=profile,
            sidecar=tmp_path / "providers.json",
            environ={"MATRIX_TEST_KEY": "test-fixture"},
            registry_env=lambda: {},
        )
        http = HttpClient(urllib.request.build_opener(urllib.request.ProxyHandler({})))
        engine = make_engine(
            tmp_path, plan, api=ApiTransport(providers, http=http), grok=subscription
        )
        devin = make_guarded_engine(
            tmp_path, FAKE_FUSION_BRIDGE_NOTICE="id-only", FAKE_FUSION_MCP_WRAPPERS="1"
        )
        core, *_ = await ready_core(
            tmp_path,
            chatgpt_engine=engine,
            devin_engine=devin.engine,
            factory_engine=factory_peer(tmp_path, monkeypatch),
            antigravity_engine=antigravity_peer(tmp_path, steering=agy_steering),
            providers=providers,
        )
        try:
            await until(lambda: core.catalog.find("devin:" + PROFILES["devin"][0]), timeout=20)
            models = {}
            for backend in BACKENDS:
                native, _ = PROFILES[backend.fusion_backend]
                (row,) = [
                    r
                    for r in core.catalog.models
                    if r.get("fusionBackend") == backend.fusion_backend
                    and (
                        r["id"] == backend.prefix + native
                        or backend.fusion_backend == "api"
                        and r["label"] == "DS 4.1 Flash"
                    )
                ]
                models[backend.fusion_backend] = row["id"]
            yield core, models, plan, api
        finally:
            await core.shutdown()


async def configure(core, models, main, worker, light):
    seats = {"main": main, "worker": worker, "light": light}
    levels = {f"{role}:{models[name]}": PROFILES[name][1] for role, name in seats.items()}
    for key, value in {
        "fusionMain": models[main],
        "fusionWorkers": [models[worker]],
        "fusionLight": models[light],
        "fusionReasoning": levels,
    }.items():
        await core.call("settings.set", {"key": key, "value": value})


def factory_turns(tmp_path, backend="factory"):
    return [
        json.loads(path.read_text(encoding="utf-8"))
        for path in (tmp_path / f"{backend}-peer").glob("*.turn")
    ]
