# --------------------------------------------------------------------------
# Info      :   Exercise frozen dispatch at the Responses wire boundary.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   No provider, account or model is required for these regression cases.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Keep first dispatch sparse without weakening the local authorization boundary."""

from __future__ import annotations

import asyncio

import pytest

from core.fusion.work_order_tools import declarations, dispatch
from core.provider.inference import Shape, build_request
from desktop.core.provider.openai.responses import build_request as plan_request
from tests.test_fusion_v12_contract import _Driver, _api


@pytest.mark.parametrize("build", [build_request, plan_request], ids=["neutral", "plan"])
@pytest.mark.parametrize("flat", [True, False])
def test_responses_exposes_only_public_operations_and_does_not_invent_push_authority(build, flat):
    body = build(
        model="demo",
        instructions="",
        items=[],
        tools=declarations(),
        reasoning=None,
        shape=Shape(flat_tools=flat),
    )
    tools = {t["name"]: t for t in (body["tools"] if flat else body["tools"][0]["tools"])}
    assert set(tools) == {
        "plan_init",
        "task_join",
        "task_budget",
        "task_push",
        "resume",
        "task_get_result",
    }
    push = tools["task_push"]
    assert push["strict"] is False
    assert push["parameters"]["required"] == ["task_id"]
    assert set(push["parameters"]["properties"]) == {"task_id"}
    assert push["parameters"]["additionalProperties"] is False


@pytest.mark.parametrize("name", ["delegate_task", "delegate_tasks", "plan_join", "task_push"])
def test_legacy_arguments_cannot_resolve_a_public_driver_method(name):
    class NoLookup:
        def __getattr__(self, key):
            pytest.fail(f"Resolved {key} before validating the request")

    assert asyncio.run(dispatch(NoLookup(), name, {"unit": "s0", "resume": True}))[0] == 400


def test_resume_rejects_boolean_and_text_discriminators_without_a_start(tmp_path):
    async def scenario():
        driver = _Driver()
        api = _api(tmp_path / "jobs.sqlite", driver)
        _, plan = await api.plan_init("Check inventory")
        task_id = plan["tasks"][0]["task_id"]
        for value in (True, "1"):
            assert (await api.resume(value, task_id))[0] == 400
        assert (await api.resume(1, task_id))[0] == 409  # A queued or planned task is not paused.
        assert not driver.starts

    asyncio.run(scenario())
