# --------------------------------------------------------------------------
# Info      :   Verify neutral model descriptors at the engine's actual catalog boundary.
# Author    :   WittyCode contributors
# Date      :   2026-12-11
# Guide     :   Local peers and all fixture state belong to the managed test run.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Shared capabilities retain their values without importing a backend into the model type."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from dataclasses import asdict, replace
from types import SimpleNamespace

from core.provider.model import ModelInfo
from core.provider.devin.models import DevinModel
from tests.chatgpt_support import make_engine
from tests.fake_responses import FakeResponses
from tests.test_catalog import spec


def test_model_info_is_backend_independent_and_preserves_descriptor_fields():
    subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; from core.provider.model import ModelInfo; "
                "assert {m for m in sys.modules if m.startswith('core.provider.')} == {'core.provider.model'}"
            ),
        ],
        check=True,
        capture_output=True,
        timeout=15,
    )
    info = ModelInfo("example", "Example", ("low", "high"), "low", 8192, "Description", False)
    assert json.loads(json.dumps(asdict(info))) == {
        "id": "example",
        "display_name": "Example",
        "efforts": ["low", "high"],
        "default_effort": "low",
        "context_window": 8192,
        "description": "Description",
        "supports_images": False,
        "service_tiers": [],
    }
    assert replace(info, context_window=16384).context_window == 16384
    assert info.context_window == 8192


def test_engine_model_producers_return_the_same_neutral_capabilities(tmp_path):
    async def run():
        with FakeResponses(
            models=[
                {
                    "slug": "plan-fixture",
                    "display_name": "Plan Fixture",
                    "visibility": "list",
                    "context_window": 8192,
                    "service_tiers": ["priority"],
                }
            ]
        ) as fake:
            engine = make_engine(tmp_path, fake)
            try:
                plan_models = await engine.list_models()
                assert len(plan_models) == 1 and type(plan_models[0]) is ModelInfo
                plan = engine.model_info("plan-fixture")
                assert type(plan) is ModelInfo and plan.context_window == 8192
                assert plan.service_tiers == ("priority",)
                api_spec = spec(images=False)
                engine.api = SimpleNamespace(spec=lambda _: api_spec)
                api = engine.model_info(api_spec.id)
                assert type(api) is ModelInfo
                assert (api.id, api.efforts, api.context_window, api.supports_images) == (
                    api_spec.id,
                    api_spec.efforts,
                    api_spec.window,
                    False,
                )
                engine.settings.factory_enabled = engine.settings.devin_enabled = True
                engine.factory = SimpleNamespace(
                    model_info=lambda _: ModelInfo(
                        "native", "Factory Fixture", ("low", "high"), "high", 4096
                    )
                )
                factory = engine.model_info("factory:native")
                assert factory == ModelInfo(
                    "factory:native",
                    "Factory Fixture",
                    ("low", "high"),
                    "high",
                    4096,
                    supports_images=True,
                )
                engine.devin = SimpleNamespace(
                    model_info=lambda _: DevinModel(
                        id="native",
                        display_name="Devin Fixture",
                        efforts=("medium",),
                        default_effort="medium",
                        context_window=16384,
                        note="Free",
                        supports_images=True,
                    )
                )
                devin = engine.model_info("devin:native")
                assert devin == ModelInfo(
                    "devin:native", "Devin Fixture", ("medium",), "medium", 16384, "Free"
                )
                engine.settings.antigravity_enabled = True
                engine.antigravity = SimpleNamespace(
                    model_info=lambda _: ModelInfo(
                        "native", "Antigravity Fixture", ("high",), "high"
                    )
                )
                antigravity = engine.model_info("antigravity:native")
                assert antigravity == ModelInfo(
                    "antigravity:native", "Antigravity Fixture", ("high",), "high"
                )
                assert (
                    api.service_tiers
                    == factory.service_tiers
                    == devin.service_tiers
                    == antigravity.service_tiers
                    == ()
                )
                assert engine.plan_directory.model_info("plan-fixture") is plan
                assert engine.plan_directory.__class__.__module__ == "core.provider.chatgpt.models"
                assert (
                    engine.plan_directory.model_window("plan-fixture")
                    == engine.model_window("plan-fixture")
                    == 8192
                )
                engine.settings.chatgpt_enabled = True
                scope = engine.plan_directory.service_tier_scope()
                assert scope and engine.plan_directory.supports_service_tier(
                    "plan-fixture", scope, "priority"
                )
                tier = await engine.plan_directory.turn_service_tier(
                    "plan-fixture", scope, "priority"
                )
                assert tier.model == "plan-fixture" and tier.tier == "priority"
                engine.plan_directory.invalidate()
                assert engine.plan_directory.model_window("plan-fixture") is None
                assert engine.plan_directory.service_tier_scope() == ""
            finally:
                await engine.close_all()

    asyncio.run(run())
