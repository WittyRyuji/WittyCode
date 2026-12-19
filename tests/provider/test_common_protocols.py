# --------------------------------------------------------------------------
# Info      :   Exercise every shared wire codec through the same public operations.
# Author    :   WittyCode contributors
# Date      :   2026-12-11
# Guide     :   Use synthetic protocol packets; no account, user data or network is required.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Shared entry points preserve wire-specific bodies, completion, usage and failure facts."""

from __future__ import annotations

import asyncio
import copy
import json

import pytest

from core.harness.errors import WittyHarnessError
from core.provider.common import anthropic_messages, bedrock_converse, chat_completions, responses
from core.provider.common.route import Route
from core.provider.inference import Finished, TextDelta, Usage
from tests.llm_support import event_frame, lines_of

PROTOCOLS = [responses, anthropic_messages, chat_completions, bedrock_converse]


def packets(protocol):
    if protocol is responses:
        return [
            {"type": "response.output_text.delta", "item_id": "msg_1", "delta": "hello"},
            {
                "type": "response.completed",
                "response": {"usage": {"input_tokens": 12, "output_tokens": 3}},
            },
        ]
    if protocol is anthropic_messages:
        return [
            {
                "type": "message_start",
                "message": {"usage": {"input_tokens": 12, "output_tokens": 0}},
            },
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {"type": "text", "text": ""},
            },
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": "hello"},
            },
            {"type": "content_block_stop", "index": 0},
            {
                "type": "message_delta",
                "delta": {"stop_reason": "end_turn"},
                "usage": {"output_tokens": 3},
            },
            {"type": "message_stop"},
        ]
    if protocol is chat_completions:
        return [
            {"choices": [{"delta": {"content": "hello"}}]},
            {
                "choices": [{"finish_reason": "stop"}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 3},
            },
            "[DONE]",
        ]
    return [
        event_frame("contentBlockDelta", {"contentBlockIndex": 0, "delta": {"text": "hello"}}),
        event_frame("contentBlockStop", {"contentBlockIndex": 0}),
        event_frame("messageStop", {"stopReason": "end_turn"}),
        event_frame("metadata", {"usage": {"inputTokens": 12, "outputTokens": 3}}),
    ]


async def chunks(pieces):
    for piece in pieces:
        # Split the binary framing across transport reads as a real HTTP client may do.
        for at in range(0, len(piece), 7):
            yield piece[at : at + 7]


@pytest.mark.parametrize(
    "protocol", PROTOCOLS, ids=lambda module: module.__name__.rsplit(".", 1)[1]
)
def test_malformed_protocol_packets_do_not_log_the_wire_text(protocol, caplog):
    async def run():
        marker = "private malformed packet"
        corrupt = (
            event_frame("contentBlockDelta", marker) if protocol is bedrock_converse else marker
        )
        pieces = [corrupt, *packets(protocol)]
        stream = chunks(pieces) if protocol is bedrock_converse else lines_of(pieces)
        events = [event async for event in protocol.read_stream(stream, "codec.invalid")]
        assert isinstance(events[-1], Finished) and marker not in caplog.text

    asyncio.run(run())


@pytest.mark.parametrize(
    "protocol", PROTOCOLS, ids=lambda module: module.__name__.rsplit(".", 1)[1]
)
def test_shared_operations_build_and_read_without_changing_the_neutral_request(protocol):
    request = {
        "model": "local-id",
        "instructions": "be concise",
        "input": [
            {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Hi"}]}
        ],
        "tools": [
            {
                "type": "function",
                "name": "read_file",
                "parameters": {"type": "object", "properties": {}},
            }
        ],
    }
    original = copy.deepcopy(request)
    kind = {responses: "responses", anthropic_messages: "anthropic", chat_completions: "chat"}.get(
        protocol, "converse"
    )
    route = Route(kind, "https://codec.invalid/v1", "wire-model", max_output=64)
    body = protocol.build_body(request, route)
    assert request == original and "Hi" in json.dumps(body) and "read_file" in json.dumps(body)
    assert body.get("model", "wire-model") == "wire-model"

    async def run():
        pieces = packets(protocol)
        stream = chunks(pieces) if protocol is bedrock_converse else lines_of(pieces)
        return [event async for event in protocol.read_stream(stream, route.origin)]

    events = asyncio.run(run())
    assert "".join(event.text for event in events if isinstance(event, TextDelta)) == "hello"
    assert isinstance(events[-1], Finished) and events[-1].usage == Usage(
        12, 0, 3, 0, 0 if protocol is anthropic_messages else None
    )
    assert sum(isinstance(event, Finished) for event in events) == 1


@pytest.mark.parametrize(
    "protocol", PROTOCOLS, ids=lambda module: module.__name__.rsplit(".", 1)[1]
)
def test_shared_reader_keeps_a_delta_but_never_completes_an_unconfirmed_stream(protocol):
    async def run():
        pieces = packets(protocol)[:3] if protocol is anthropic_messages else packets(protocol)[:1]
        stream = chunks(pieces) if protocol is bedrock_converse else lines_of(pieces)
        seen = []
        with pytest.raises(WittyHarnessError, match="harness.stream.interrupted") as caught:
            async for event in protocol.read_stream(stream, "codec.invalid"):
                seen.append(event)
        assert caught.value.code == 502 and caught.value.provider_code == "stream"
        assert caught.value.sent == "yes" and caught.value.transient is False
        assert any(isinstance(event, TextDelta) for event in seen)
        assert not any(isinstance(event, Finished) for event in seen)

    asyncio.run(run())


@pytest.mark.parametrize(
    "protocol", PROTOCOLS, ids=lambda module: module.__name__.rsplit(".", 1)[1]
)
def test_shared_failure_maps_the_wire_fact_used_by_its_reader(protocol):
    if protocol is bedrock_converse:
        packet = event_frame("throttlingException", {"message": "try later"}, kind="exception")
        expected = protocol.failure(protocol.parse_frame(packet))
        source = chunks([packet])
        assert expected.status == 429
    else:
        error = {"message": "try later", "code": "rate_limit", "type": "rate_limit"}
        packet = (
            {"type": "response.failed", "response": {"error": error}}
            if protocol is responses
            else {"type": "error", "error": error}
        )
        expected = protocol.failure(packet)
        source = lines_of([packet])
    assert isinstance(expected, WittyHarnessError) and expected.provider_message == "try later"
    assert expected.provider_code == (
        "throttlingException" if protocol is bedrock_converse else "rate_limit"
    )

    async def run():
        with pytest.raises(WittyHarnessError) as caught:
            async for _ in protocol.read_stream(source):
                pytest.fail("an error packet produced a success event")
        failure = caught.value
        assert failure.sent == "yes" and failure.reason == expected.reason
        assert failure.provider_message == expected.provider_message
        assert failure.provider_code == expected.provider_code
        assert failure.to_payload() == expected.to_payload()
        assert "try later" not in str(failure.to_payload())

    asyncio.run(run())
