# --------------------------------------------------------------------------
# Info      :   A role-only/start-only API response is accepted work, not a reason to blindly…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-13
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""A role-only/start-only API response is accepted work, not a reason to blindly resend on EOF."""

from __future__ import annotations

import asyncio

import pytest

from core.harness.errors import WittyHarnessError
from core.prompt.input import user_message
from core.harness.runtime import AgentLoop, Observer
from core.provider.common.bedrock_converse import read_stream as bedrock_read_stream
from core.provider.common.chat_completions import read_stream as chat_read_stream
from tests.llm_support import event_frame, lines_of
from tests.test_harness_loop import FakeTools


@pytest.mark.parametrize(
    "kind", ["chat", "converse", "converse_partial", "converse_bad_crc", "converse_bad_length"]
)
def test_an_accepted_empty_api_stream_is_not_resent_after_eof(kind):
    requests = []

    async def chunks():
        frame = event_frame("messageStart", {"role": "assistant"})
        if kind == "converse_partial":
            frame = frame[:15]
        elif kind == "converse_bad_crc":
            frame = frame[:-1] + bytes([frame[-1] ^ 1])
        elif kind == "converse_bad_length":
            frame = b"\xff" * 12
        yield frame

    async def stream(request):
        requests.append(request)
        if kind == "chat":
            events = chat_read_stream(
                lines_of([{"id": "demo-response", "choices": [{"delta": {"role": "assistant"}}]}])
            )
        else:
            events = bedrock_read_stream(chunks())
        async for event in events:
            yield event

    loop = AgentLoop(
        stream,
        FakeTools(),
        Observer(),
        model="demo-model",
        reasoning=None,
        instructions="",
        retry_delays=(0, 0),
    )
    with pytest.raises(WittyHarnessError) as caught:
        asyncio.run(loop.run([user_message("go")]))
    assert caught.value.provider_code == "stream"
    assert len(requests) == 1
