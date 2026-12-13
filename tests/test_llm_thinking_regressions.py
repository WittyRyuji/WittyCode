# --------------------------------------------------------------------------
# Info      :   Modern Claude request contracts and signature-only reasoning, without real…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-13
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Modern Claude request contracts and signature-only reasoning, without real credentials."""

from __future__ import annotations

from dataclasses import replace

import pytest

from core.provider.inference import history_item
from core.provider.common.anthropic_messages import (
    build_body as anthropic_build_body,
    anthropic_messages,
    read_stream as anthropic_read_stream,
)
from core.provider.common.bedrock_converse import (
    build_body as bedrock_build_body,
    converse_messages,
    invoke_body,
)
from core.provider.common.route import ANTHROPIC, Route
from tests.llm_support import collect, lines_of


@pytest.mark.parametrize(
    "model",
    [
        "claude-opus-5-5",
        "claude-sonnet-5-5",
        "claude-haiku-5-5",
        "claude-fable-5-2",
        "claude-mythos-5-2",
        "claude-mythos-preview",
        "claude-opus-4-7",
        "claude-opus-4-8",
        "claude-sonnet-4-6",
    ],
)
def test_modern_claude_uses_adaptive_thinking_in_every_adapter(model):
    request = {
        "model": model,
        "input": [],
        "instructions": "stable",
        "reasoning": {"effort": "high"},
    }
    route = Route(ANTHROPIC, "https://example.com", model, max_output=8000)
    for body in (anthropic_build_body(request, route), invoke_body(request, route)):
        assert body["thinking"] == {"type": "adaptive"}
        assert body["output_config"] == {"effort": "high"}
    bedrock = bedrock_build_body(request, replace(route, model="us.anthropic." + model + "-v1:0"))
    assert bedrock["additionalModelRequestFields"] == {
        "thinking": {"type": "adaptive"},
        "output_config": {"effort": "high"},
    }


@pytest.mark.parametrize("model", ["claude-opus-4-6", "claude-sonnet-4-6", "claude-mythos-preview"])
@pytest.mark.parametrize("effort", ["minimal", "xhigh"])
def test_unsupported_adaptive_effort_is_refused_instead_of_silently_changed(model, effort):
    from core.harness.errors import WittyHarnessError

    request = {"input": [], "reasoning": {"effort": effort}}
    with pytest.raises(WittyHarnessError, match="harness.thinking.effort") as caught:
        anthropic_build_body(request, Route(ANTHROPIC, "https://example.com", model))
    assert caught.value.params == {"effort": effort} and caught.value.sent == "no"


def test_the_direct_anthropic_route_preserves_explicit_enable_thinking():
    from core.provider.api.transport import route_of
    from tests.test_llm_backend import spec_of

    route = route_of(spec_of("anthropic", native="claude-opus-4-7", thinking=4096), None, {})
    assert route.thinking == 4096
    assert anthropic_build_body({"input": []}, route)["thinking"] == {"type": "adaptive"}


def test_off_survives_the_internal_request_but_is_not_sent_as_an_openai_parameter():
    from core.provider.common.responses import build_request
    from core.provider.common.responses import build_body as responses_build_body

    request = build_request(
        model="api:demo:model", instructions="", items=[], tools=[], reasoning="off"
    )
    route = Route(ANTHROPIC, "https://example.com", "claude-opus-4-7", thinking=4096)
    assert anthropic_build_body(request, route)["thinking"] == {"type": "disabled"}
    assert bedrock_build_body(request, route)["additionalModelRequestFields"]["thinking"] == {
        "type": "disabled"
    }
    assert not any(key.startswith("wc_") for key in responses_build_body(request, route))


@pytest.mark.parametrize(
    "model", ["claude-fable-5-2", "claude-mythos-preview", "claude-opus-5-5", "claude-sonnet-5-5"]
)
def test_off_is_refused_locally_when_a_model_cannot_disable_thinking(model):
    from core.harness.errors import WittyHarnessError

    request = {"input": [], "reasoning": {"effort": "off"}}
    with pytest.raises(WittyHarnessError, match="harness.thinking.required"):
        anthropic_build_body(request, Route(ANTHROPIC, "https://example.com", model))


def test_older_or_compatible_models_keep_manual_budgets():
    request = {"input": [], "reasoning": {"effort": "high"}}
    for model in ("claude-sonnet-4-5", "claude-3-7-sonnet-latest", "deepseek-v4-pro"):
        body = anthropic_build_body(
            request, Route(ANTHROPIC, "https://example.com", model, max_output=32000)
        )
        assert body["thinking"]["type"] == "enabled" and "budget_tokens" in body["thinking"]
        assert "output_config" not in body


def test_signature_only_thinking_survives_parse_history_and_both_replay_formats():
    route = Route(ANTHROPIC, "https://example.com", "claude-opus-5-5")
    events = [
        {"type": "message_start", "message": {"id": "demo-message", "usage": {"input_tokens": 20}}},
        {
            "type": "content_block_start",
            "index": 0,
            "content_block": {"type": "thinking", "thinking": "", "signature": "demo-signature"},
        },
        {"type": "content_block_stop", "index": 0},
        {"type": "message_stop"},
    ]
    from core.provider.inference import ItemDone

    parsed = collect(anthropic_read_stream(lines_of(events), route.origin))
    item = history_item(next(e.item for e in parsed if isinstance(e, ItemDone)))
    assert item["wc_signature"] == "demo-signature"
    message = {
        "type": "message",
        "role": "assistant",
        "content": [{"type": "output_text", "text": "answer"}],
    }
    assert anthropic_messages([item, message], route.origin)[0]["content"][0] == {
        "type": "thinking",
        "thinking": "",
        "signature": "demo-signature",
    }
    assert converse_messages([item, message], route.origin)[0]["content"][0] == {
        "reasoningContent": {"reasoningText": {"text": "", "signature": "demo-signature"}}
    }
    assert (
        anthropic_messages([item], route.origin) == converse_messages([item], route.origin) == []
    ), "orphan signatures are not valid assistant messages"
