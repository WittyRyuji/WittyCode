# --------------------------------------------------------------------------
# Info      :   Exercise a production model route with no app, execution loop, account files or network.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   The in-memory transport distinguishes a confirmed completion from EOF after a visible delta.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace


def test_cold_api_stream_without_a_desktop_or_harness(tmp_path):
    subprocess.run([sys.executable, "-IB", str(Path(__file__).resolve())], cwd=tmp_path, check=True)
    assert not list(tmp_path.iterdir())


async def exercise():
    class Isolate:
        def find_spec(self, fullname, path, target=None):
            if fullname in {"core.harness", "core.harness.errors"}:
                return None
            if fullname.split(".")[0] in {"desktop", "workspace", "tests"} or fullname.startswith(
                ("core.harness", "core.fusion")
            ):
                raise AssertionError(fullname)

    sys.meta_path.insert(0, Isolate())
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from core.provider.api.transport import ApiTransport
    from core.provider.api.models import ApiModels, ApiModelSpec
    from core.provider.common.http import StreamGroup
    from core.provider.inference import Finished, TextDelta
    from core.harness.errors import WittyHarnessError

    spec = ApiModelSpec(
        id="api:sample:one",
        native="one",
        display="Example",
        provider_id="sample",
        provider_name="Example",
        kind="generic-chat-completion-api",
        base_url="https://example.invalid/v1",
        window=4096,
        max_output=32,
        reasoning="",
        images=False,
        bearer=False,
        headers=(),
        extra_args={},
        key=SimpleNamespace(mode="none"),
    )
    taken = []
    closed = []
    end = True

    async def stream_lines(method, url, *, headers, json_body, timeout, group):
        assert group is store.streams
        taken.append((method, url, json_body["messages"]))
        try:
            yield 'data: {"choices":[{"delta":{"content":"hello"}}]}'
            yield ""
            if end:
                yield 'data: {"choices":[{"finish_reason":"stop"}]}'
        finally:
            closed.append(True)

    store = SimpleNamespace(
        api_stamp=lambda: (0, 0),
        api_models=lambda: [spec],
        api_key=lambda _: None,
        api_headers=lambda _: {},
    )
    store.directory = ApiModels(store)
    store.streams = StreamGroup()
    backend = ApiTransport(store, SimpleNamespace(stream_lines=stream_lines))
    assert [model.id for model in backend.models()] == [spec.id] and not taken
    codecs = {
        "core.provider.common.chat_completions",
        "core.provider.common.bedrock_converse",
        "core.provider.common.anthropic_messages",
        "core.provider.common.responses",
    }
    assert not codecs.intersection(sys.modules)
    request = {
        "model": spec.id,
        "input": [
            {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Hi"}]}
        ],
    }
    events = [event async for event in backend.stream(request)]
    assert any(isinstance(event, TextDelta) for event in events) and isinstance(
        events[-1], Finished
    )
    end = False
    partial = []
    try:
        async for event in backend.stream(request):
            partial.append(event)
    except WittyHarnessError as error:
        assert error.provider_code == "stream"
    else:
        raise AssertionError("unconfirmed stream returned successfully")
    assert any(isinstance(event, TextDelta) for event in partial) and not any(
        isinstance(event, Finished) for event in partial
    )
    assert (
        taken
        == [("POST", spec.base_url + "/chat/completions", [{"role": "user", "content": "Hi"}])] * 2
    )
    assert closed == [True, True] and codecs.intersection(sys.modules) == {
        "core.provider.common.chat_completions"
    }


if __name__ == "__main__":
    asyncio.run(exercise())
