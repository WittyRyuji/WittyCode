# --------------------------------------------------------------------------
# Info      :   The live Fusion pair scenario on test doubles: every group, same task and verdict.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-06
# Guide     :   Local fakes for Plan, a Chat Completions API, an Anthropic Messages API and Devin.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The live Fusion pair scenario on test doubles: every group, same task and verdict.

This is the synthetic half of the Fusion acceptance: it proves the scenario, the scripts of the
two roles and the verdict before any real request. A synthetic pass is not a live pass.
"""

from __future__ import annotations

import asyncio
import json
import re
import urllib.request
from pathlib import Path

import pytest

from core.provider.api.backend import ApiBackend
from core.provider.api.store import ProviderStore
from core.provider.openai.http import HttpClient
from evals.live_fusion_pairs.scenario import GROUPS, TARGET, run_group
from tests.chatgpt_support import make_engine
from tests.fake_responses import DEFAULT_MODELS, FakeResponses, call, say
from tests.fusion_acp_support import make_guarded_engine
from tests.fusion_backend_support import api_call
from tests.llm_support import FakeApi
from tests.test_app_api import says
from tests.test_llm_anthropic import block, delta, end, start, stop

PROPOSAL = {
    "tasks": [
        {
            "id": "status",
            "goal": f"Write the code word from evidence.txt to {TARGET}",
            "paths": ["notes"],
            "acceptance": f"{TARGET} holds the code word",
        }
    ]
}
LOCAL = ("plan", "api", "anthropic")
pytestmark = pytest.mark.fusion_gates  # Every gate on, as the product defaults them.


def output_of(body, call_id):
    """A tool output by call id, in the Responses, Chat Completions or Messages format."""
    for item in body.get("input") or []:
        if item.get("type") == "function_call_output" and item.get("call_id") == call_id:
            return json.loads(item["output"])
    for message in body.get("messages") or []:
        if message.get("role") == "tool" and message.get("tool_call_id") == call_id:
            return json.loads(message["content"])
        content = message.get("content")
        for part in content if isinstance(content, list) else []:
            if part.get("type") == "tool_result" and part.get("tool_use_id") == call_id:
                value = part.get("content")
                if isinstance(value, list):
                    value = "".join(p.get("text", "") for p in value)
                return json.loads(value)
    raise AssertionError(f"no output for {call_id}")


class Wire:
    """One backend's script in its own wire format."""

    def __init__(self, name, fake):
        self.name, self.fake = name, fake

    def text(self, value):
        if self.name == "plan":
            return say(value)
        if self.name == "api":
            return says(value)
        return [
            start(),
            block(0, {"type": "text", "text": ""}),
            delta(0, type="text_delta", text=value),
            stop(0),
            *end(),
        ]

    def tool(self, name, args, call_id):
        if self.name == "plan":
            return call(name, args, call_id=call_id, item_id=f"fc-{call_id}")
        if self.name == "api":
            return api_call(args, name, call_id)
        return [
            start(),
            block(0, {"type": "tool_use", "id": call_id, "name": name, "input": {}}),
            delta(0, type="input_json_delta", partial_json=json.dumps(args)),
            stop(0),
            *end("tool_use"),
        ]

    def script(self, *turns):
        self.fake.script(*turns)


def script(group, wires, project, variant=""):
    """``variant``: ``wrong_read`` (Main first asks for an un-notified run) or ``refused_write``."""
    main = wires.get(group.main)
    planner = next(
        (wires[n] for n in (group.main, *group.candidates) if n in LOCAL and n in wires), None
    )
    chosen = "api" if group.name == "select" else group.candidates[0]
    expert = wires.get(chosen)

    def task(body):
        return output_of(body, "plan")[1]["tasks"][0]["task_id"]

    def word():
        found = re.search(r"code word is ([A-Z0-9-]+)", (project / "evidence.txt").read_text())
        return found.group(1)

    if main is not None:
        main.script(
            main.tool("declare_topic", {"kind": "simple", "intent": "execute", "topic": "x"}, "d"),
            main.tool("plan_init", {"goal": f"Write the code word to {TARGET}"}, "plan"),
        )
    planner.script(planner.text(json.dumps(PROPOSAL)))
    if main is not None:
        main.script(
            lambda b: main.tool("task_join", {"task_id": task(b)}, "join"),
            lambda b: main.tool("task_budget", {"task_id": task(b), "is_newrun": 1}, "budget"),
            lambda b: main.tool("task_push", {"task_id": task(b)}, "push"),
            main.text("Waiting for the expert."),
        )
        if variant == "wrong_read":  # As a DeepSeek Main did after the run-0 notice: ask for run 1.
            main.script(
                lambda b: main.tool("task_get_result", {"task_id": task(b), "run_turn": 1}, "wrong")
            )
        main.script(
            lambda b: main.tool("task_get_result", {"task_id": task(b), "run_turn": 0}, "result0"),
        )
        if group.adaptive:
            main.script(
                lambda b: main.tool(
                    "task_budget",
                    {
                        "task_id": task(b),
                        "is_newrun": 0,
                        "last_run_result": output_of(b, "result0")[1],
                    },
                    "budget2",
                ),
                lambda b: main.tool("resume", {"typeid": 1, "id": task(b)}, "resume"),
                main.text("Continuing."),
                lambda b: main.tool(
                    "task_get_result", {"task_id": task(b), "run_turn": 1}, "result1"
                ),
            )
        main.script(main.text(f"{TARGET} holds the code word."))
    if expert is not None:
        expert.script(expert.tool("read_file", {"file_path": "evidence.txt"}, "read"))
        if variant == "refused_write":  # A write outside the frozen paths, then the right one.
            expert.script(
                lambda _b: expert.tool(
                    "create_file", {"file_path": "elsewhere.txt", "content": word()}, "stray"
                )
            )
        expert.script(
            lambda _b: expert.tool(
                "create_file", {"file_path": TARGET, "content": word()}, "write"
            ),
            expert.text("Wrote the code word."),
        )


async def run_doubles(tmp_path, monkeypatch, group, variant=""):
    """Run one group on the doubles and return its row (the assertions stay with the tests)."""
    luna = {**DEFAULT_MODELS[0], "slug": "gpt-6-luna", "display_name": "Luna 6"}
    with (
        FakeResponses(models=[*DEFAULT_MODELS, luna]) as plan,
        FakeApi() as api,
        FakeApi() as anthropic,
    ):
        models = tmp_path / "models.json"
        entries = [
            ("deepseek-flash", api, "generic-chat-completion-api", "DeepSeek Flash"),
            ("claude-sonnet-5-5", anthropic, "anthropic", "Sonnet 5.5"),
        ]
        models.write_text(
            json.dumps(
                {
                    "customModels": [
                        {
                            "model": native,
                            "displayName": label,
                            "baseUrl": fake.base_url,
                            "apiKey": "${PAIR_TEST_KEY}",
                            "provider": kind,
                            "maxContextLimit": 64000,
                            "reasoningEffort": "medium",
                        }
                        for native, fake, kind, label in entries
                    ]
                }
            ),
            encoding="utf-8",
        )
        providers = ProviderStore(
            models_file=models,
            sidecar=tmp_path / "providers.json",
            environ={"PAIR_TEST_KEY": "test-fixture"},
            registry_env=lambda: {},
        )
        http = HttpClient(urllib.request.build_opener(urllib.request.ProxyHandler({})))
        engine = make_engine(tmp_path, plan, api=ApiBackend(providers, http=http))
        devin = make_guarded_engine(
            tmp_path, FAKE_FUSION_BRIDGE_NOTICE="id-only", FAKE_FUSION_MCP_WRAPPERS="1"
        )
        engine.devin = devin.engine
        await devin.engine.list_models()
        specs = {s.native: s.id for s in providers.api_models()}
        pages = {
            "plan": "chatgpt:gpt-6-luna",
            "api": specs["deepseek-flash"],
            "anthropic": specs["claude-sonnet-5-5"],
            "devin": "devin:swe-2-high",
        }
        efforts = {"plan": "low", "api": "low", "anthropic": "low", "devin": "medium"}
        project = tmp_path / "proj"
        wires = {"plan": Wire("plan", plan), "api": Wire("api", api)}
        wires["anthropic"] = Wire("anthropic", anthropic)
        project.mkdir()
        original = run_group.__globals__["prepare"]

        def prepare_and_script(path: Path) -> str:
            code = original(path)
            script(group, wires, path, variant)
            return code

        monkeypatch.setitem(run_group.__globals__, "prepare", prepare_and_script)
        # The guarded Devin double plans the first line after its marker as the goal.
        text = (
            f"[fusion-v12-matrix] Write the code word from evidence.txt to {TARGET}."
            if group.main == "devin"
            else ""
        )
        try:
            row = await run_group(engine, group, pages, efforts, project, seconds=90, text=text)
        finally:
            await engine.close_all()
            await devin.engine.close_all()
        return row


@pytest.mark.parametrize("name", sorted(GROUPS))
def test_every_live_fusion_group_passes_its_verdict_on_test_doubles(tmp_path, monkeypatch, name):
    group = GROUPS[name]
    row = asyncio.run(run_doubles(tmp_path, monkeypatch, group))
    assert row["status"] == "passed", json.dumps(row)
    selected = row["selected"][0]["backend"]
    assert selected == ("api" if name == "select" else group.candidates[0])
    if group.adaptive:
        # The whole chain: one push, a step pause with its checkpoint, a repeat estimate that
        # doubles the used steps, one resume on the same binding, then a completed delivery.
        assert [r["outcome"] for r in row["runs"]] == ["paused", "completed"]
        assert [r["checkpoint"] for r in row["runs"]] == [True, False]
        assert row["runs"][0]["steps"] == 1 and row["allowances"] == [1, 2]
        calls = [c[0] for c in row["main_calls"] if c[1] == 0]
        assert calls.count("task_push") == 1 and calls.count("resume") == 1
        assert row["expert_sessions"] == 1 and row["delivered"]
        # Main heard of each run before it read it: run 0, then the resumed run 1.
        assert [n[0] for n in row["notices"]] == ["turn_ended", "turn_ended"]
        assert [n[2] for n in row["notices"]] == [0, 1]
    if name == "select-quality":
        assert "preference 100" in row["selection_reason"][0], row["selection_reason"]


def test_a_superseded_refused_write_keeps_the_formal_result_failed_though_the_file_is_right(
    tmp_path, monkeypatch
):
    """What the first live select run showed: the file was right, the formal result failed."""
    row = asyncio.run(run_doubles(tmp_path, monkeypatch, GROUPS["select"], "refused_write"))
    assert row["delivered"] and row["expert_sessions"] == 1
    (run,) = row["runs"]
    assert run["outcome"] == "failed" and run["remaining"][0].startswith("Refused create_file")
    assert row["status"] == "not_verified"
    # Each attempt is listed on its own: the later good write does not erase the refused one.
    writes = [c for c in row["expert_calls"] if c[0] == "create_file"]
    assert [(c[1], c[3]) for c in writes] == [("elsewhere.txt", True), (TARGET, False)]
    assert writes[1][2] == "done"


def test_a_main_asking_for_an_unnotified_run_is_refused_and_nothing_is_dispatched_again(
    tmp_path, monkeypatch
):
    """What the DeepSeek Mains did after the run-0 notice: ask for run 1 (404), then read run 0."""
    row = asyncio.run(run_doubles(tmp_path, monkeypatch, GROUPS["pair-api-plan"], "wrong_read"))
    assert ["task_get_result", 404] == row["main_calls"][-2][:2] or any(
        c[:2] == ["task_get_result", 404] for c in row["main_calls"]
    )
    refusal = next(c for c in row["main_calls"] if c[:2] == ["task_get_result", 404])
    assert "work-order notification names" in refusal[2]
    assert [r["outcome"] for r in row["runs"]] == ["completed"] and row["expert_sessions"] == 1
    assert row["delivered"] and row["status"] == "not_verified"  # The verdict stays strict.
    # The notice named run 0 before Main asked for run 1: a misread, not a missing notice.
    assert row["notices"] == [["turn_ended", row["notices"][0][1], 0]]


def test_a_live_group_is_blocked_before_any_request_while_a_reservation_has_no_receipt(
    tmp_path, monkeypatch
):
    import sqlite3

    import evals.live_fusion_pairs.__main__ as live
    from evals.live_work_order.budget import initialize

    ledger = tmp_path / "budget.sqlite"
    initialize(ledger, 500_000)
    with sqlite3.connect(ledger) as db:
        db.execute("INSERT INTO posts(trial) VALUES('cut-off')")
    monkeypatch.setattr(live, "LEDGER", ledger)
    reached = []

    async def engines(*_args, **_kwargs):
        reached.append(True)
        raise AssertionError("no sign-in, catalog or model request may happen")

    monkeypatch.setattr(live, "engines", engines)
    row = asyncio.run(live.trial(tmp_path / "profile", tmp_path / "work", "adaptive"))
    assert row["status"] == "blocked" and row["pending_posts"] == [1] and not reached
    assert row["reserved_without_receipt"] == 500_000 and row["budget_before"] == 1_000_000
