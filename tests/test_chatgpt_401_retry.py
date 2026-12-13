# --------------------------------------------------------------------------
# Info      :   401 recovery reuses the selected account, refreshes once and never repeats a…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-13
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""401 recovery reuses the selected account, refreshes once and never repeats a started response."""

from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest

from core.provider.chatgpt.errors import GPTPlanError
from core.provider.common.responses import build_request
from tests.chatgpt_support import make_engine
from tests.fake_responses import FakeResponses, say


@pytest.mark.parametrize("accepted", [True, False])
def test_401_refreshes_once_and_retries_only_before_any_event(tmp_path, monkeypatch, accepted):
    async def go():
        with FakeResponses(token="new-demo-token" if accepted else "not-accepted") as fake:
            fake.script(say("done"))
            engine = make_engine(tmp_path, fake)
            renewed = []

            async def refresh(client_id, record):
                renewed.append(client_id)
                updated = replace(record, access_token="new-demo-token")
                engine.accounts.save(updated)
                return updated.access_token

            monkeypatch.setattr(engine.tokens, "_renew", refresh)
            request = build_request(
                model="gpt-6.1-sol", instructions="", items=[], tools=[], reasoning=None
            )
            if accepted:
                result = [event async for event in engine.stream(request)]
                assert (
                    result[-1].response_id
                    and fake.headers[0]["authorization"] == "Bearer new-demo-token"
                )
            else:
                with pytest.raises(GPTPlanError) as caught:
                    _ = [event async for event in engine.stream(request)]
                assert caught.value.status == 401 and caught.value.reason == "gpt.plan.rejected"
                assert caught.value.sent == "yes" and not caught.value.terminal
            assert len(renewed) == 1

    asyncio.run(go())
