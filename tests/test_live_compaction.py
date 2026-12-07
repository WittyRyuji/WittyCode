# --------------------------------------------------------------------------
# Info      :   The live compaction check, run against the local stand-in at the real window size.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-08
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The live compaction check, run against the local stand-in at the real window size: the filled
conversation is compacted before the first question, and the request after it is about a tenth of
a 256K window. The stand-in's usage figures are scripted, so the size is also read from what was
actually sent."""

from __future__ import annotations

import asyncio
import random

from core.harness import compact
from evals.live import compaction
from tests.chatgpt_support import ACCESS_TOKEN, make_engine
from tests.fake_responses import FakeResponses, say, usage
from tests.test_chatgpt_compaction import is_summary_request

WINDOW = 256_000
ASTRA = {
    "slug": compaction.MODEL,
    "display_name": "GPT-6-Astra",
    "visibility": "list",
    "supported_reasoning_levels": [{"effort": "low"}, {"effort": "medium"}],
    "default_reasoning_level": "medium",
    "context_window": WINDOW,
}


def test_the_live_compaction_check_compacts_a_full_256k_window_to_about_a_tenth(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(compaction.secrets, "token_hex", lambda _: "abcdef")
    monkeypatch.setattr(compaction.secrets, "randbits", lambda _: 1)
    seeded = random.Random(1)
    ports = " ".join(str(seeded.randrange(20_000, 60_000)) for _ in range(400))

    async def go() -> dict:
        with FakeResponses(models=[ASTRA], token=ACCESS_TOKEN) as fake:
            fake.script(
                say(
                    "Summary.\n\nPointers:\n- svc ports: logs/<name>.log", used=usage(190_000, 600)
                ),
                say("WITTY-ABCDEF", used=usage(24_000, 20)),
                say(ports, used=usage(24_500, 20)),
            )
            engine = make_engine(tmp_path, fake)
            await engine.list_models()
            row = await compaction.run(engine, tmp_path / "project")
            requests = list(fake.requests)
            await engine.close_all()
            return row, requests

    row, requests = asyncio.run(go())
    assert row["status"] == "passed", row
    assert row["fill"]["estimate"] > WINDOW * 0.85
    assert is_summary_request(requests[0]) and not is_summary_request(requests[1])
    sent = compact.estimate_items(requests[1]["input"]) + row["fill"]["fixed"]
    assert sent <= WINDOW * compaction.AFTER, sent
