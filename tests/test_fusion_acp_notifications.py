# --------------------------------------------------------------------------
# Info      :   Guarded-bridge rejection diagnosis from staged ACP tool notifications.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-21
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Guarded-bridge rejection diagnosis from staged ACP tool notifications.

Verified real-CLI shapes (recorded traces in this project): a ``tool_call`` update carries the name and
``rawInput``; a pending call may complete its input on a later ``tool_call_update``; and
``session/request_permission`` repeats only the call id and approval meta, never the raw input.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from core.provider.acp.values import CANCELLED
from core.provider.devin.session import DevinSessionProfile
from core.fusion.native.guard import AcpRun
from core.fusion.native.tool_bridge import MCP_CALL, MCP_LIST, PREFIX, SERVER
from core.provider.acp.guarded import AcpGuardedRunner

ONCE = {"outcome": {"outcome": "selected", "optionId": "once"}}


def make_run():
    run = AcpRun(SimpleNamespace(), extensions=DevinSessionProfile().extensions)
    run.session, run.active = "private", True
    run.runner = AcpGuardedRunner(run)
    run.tools = SimpleNamespace(known=lambda tool: tool == "read_file")
    return run


def notify(run, kind="tool_call", **update):
    run._notify(
        "session/update", {"sessionId": run.session, "update": {"sessionUpdate": kind, **update}}
    )


def permit(run, call_id, meta=None, **call_fields):
    call = {"toolCallId": call_id, **call_fields}
    if meta:
        call["_meta"] = meta
    params = {
        "sessionId": run.session,
        "toolCall": call,
        "options": [{"kind": "allow_once", "optionId": "once"}],
    }
    return asyncio.run(run._request("session/request_permission", params, 0))


def meta(name):
    return {"cognition.ai/inferenceToolName": name}


def test_usage_updates_reach_only_the_bound_session_context():
    from core.session.conversation import HarnessSession
    from core.session.meter.context import ContextState

    events = []
    run = make_run()
    host = SimpleNamespace(model="native", _notify=events.append, context=ContextState())
    host.report_native_context = HarnessSession.report_native_context.__get__(host)
    run.host = host
    notify(run, "usage_update", used=23, size=4000)
    assert host.context == ContextState(used=23, window=4000, model="native")
    run.active = False
    notify(run, "usage_update", used=40, size=5000)
    assert host.context.used == 23 and events == ["context"]


def test_pending_wrapper_call_completes_before_its_permission_request():
    run = make_run()
    notify(run, toolCallId="mcp_call_tool:0#1", status="pending", _meta=meta(MCP_CALL))
    assert run._native_calls["mcp_call_tool:0#1"]["status"] == "pending"
    notify(
        run,
        "tool_call_update",
        toolCallId="mcp_call_tool:0#1",
        status="in_progress",
        rawInput={"server_name": SERVER, "tool_name": "read_file", "arguments": {}},
    )
    assert run._native_calls["mcp_call_tool:0#1"]["rawInput"]["tool_name"] == "read_file"
    # The permission request repeats only the id and approval meta; the staged target was already verified.
    assert permit(run, "mcp_call_tool:0#1", meta={"cognition.ai/permissionRule": "MCP"}) == ONCE


def test_pending_wrapper_discovery_call_also_waits_for_its_input():
    run = make_run()
    notify(run, toolCallId="mcp_list_tools:0#1", status="pending", _meta=meta(MCP_LIST))
    assert run._native_calls["mcp_list_tools:0#1"]["status"] == "pending"
    notify(
        run, "tool_call_update", toolCallId="mcp_list_tools:0#1", rawInput={"server_name": SERVER}
    )
    assert not run.violation and permit(run, "mcp_list_tools:0#1") == ONCE


@pytest.mark.parametrize(
    ("name", "raw"),
    [
        (MCP_LIST, {"server_name": SERVER}),
        (PREFIX + "read_file", {"file_path": "example.py"}),
    ],
)
def test_an_opaque_call_id_uses_explicit_tool_metadata(name, raw):
    # A real Fable run gave these calls no tool name prefix in their ids.
    run = make_run()
    notify(run, toolCallId="opaque", _meta=meta(name), rawInput=raw)
    notify(run, "tool_call_update", toolCallId="opaque", _meta=meta(name), status="in_progress")
    notify(run, "tool_call_update", toolCallId="opaque", _meta=meta(name), status="completed")
    assert run._native_calls["opaque"]["status"] == "completed"


def test_id_only_permission_uses_the_target_verified_on_the_tool_call():
    run = make_run()
    notify(
        run,
        toolCallId="mcp_call_tool:0#3",
        _meta=meta(MCP_CALL),
        rawInput={"server_name": SERVER, "tool_name": "read_file", "arguments": {}},
    )
    assert permit(run, "mcp_call_tool:0#3") == ONCE


def test_a_sparse_permission_without_any_name_is_looked_up_by_id_alone():
    run = make_run()
    notify(
        run,
        toolCallId="opaque",
        _meta=meta(MCP_CALL),
        rawInput={"server_name": SERVER, "tool_name": "read_file", "arguments": {}},
    )
    assert permit(run, "opaque") == ONCE  # No explicit name: the recorded identity alone decides.


def test_updates_for_a_verified_call_are_rechecked_not_ignored():
    run = make_run()
    notify(
        run,
        toolCallId="mcp_call_tool:0#1",
        _meta=meta(MCP_CALL),
        rawInput={"server_name": SERVER, "tool_name": "read_file", "arguments": {}},
    )
    notify(
        run, "tool_call_update", toolCallId="mcp_call_tool:0#1", status="in_progress"
    )  # Pure progress is benign.
    notify(
        run,
        "tool_call_update",
        toolCallId="mcp_call_tool:0#1",
        rawInput={"server_name": SERVER, "tool_name": "read_file", "arguments": {}},
    )  # The same input re-reported.
    assert not run.violation and permit(run, "mcp_call_tool:0#1") == ONCE


def test_native_run_decodes_only_its_supplied_statistics_profile():
    from tests.acp_extension_support import EXTENSIONS, STATS

    runner = AcpRun(SimpleNamespace(), extensions=EXTENSIONS)
    neutral = AcpRun(SimpleNamespace())
    for consumer in (runner, neutral):
        consumer.runner = AcpGuardedRunner(consumer)
        consumer.session, consumer.active = "native-session", True
        consumer._notify(EXTENSIONS.stats_method, {"sessionId": consumer.session, **STATS})
    expected = {"input": 90, "output": 8, "cacheWrite": None, "cacheRead": 30}
    assert runner.usage_by_message["prompt-1"].tokens().to_json() == expected
    assert neutral.usage_by_message == {}
    for consumer in (runner, neutral):
        consumer._notify(
            "_cognition.ai/turn_stats",
            {
                "sessionId": consumer.session,
                "turnClientMessageId": "unrelated",
                "responseDimensions": [{"uid": "output_tokens", "kind": {"value": 99}}],
            },
        )
        assert "unrelated" not in consumer.usage_by_message
