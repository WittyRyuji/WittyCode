# --------------------------------------------------------------------------
# Info      :   Per-task metrics are counted for every Fusion conversation, with the gates on or…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-19
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Per-task metrics are counted for every Fusion conversation, with the gates on or off (design section 10)."""

from __future__ import annotations

import asyncio

from core.fusion.budget.metrics import RETAINED_TASKS, Recorder
from core.fusion.team.policy import Policy
from core.fusion.team.registry import FusionRegistry
from tests.chatgpt_support import finish_turn, make_engine, until
from tests.fake_responses import FakeResponses, call, say
from tests.test_fusion_identity_runtime import _brief, _fusion, _turn

POLICY = Policy("chatgpt:gpt-6.1-sol", ("chatgpt:gpt-6-luna",), "chatgpt:gpt-6-luna")
LEGACY = {"scope": "src", "model": "chatgpt:gpt-6-luna", "role": "worker", "task": "Inspect."}
DRIVE_COUNTS = {
    "shared_hits",
    "unrated",
    "out_of_use",
    "above_qk",
    "rating_-1",
    "rating_0",
    "rating_1",
}


def _tasks(main):
    return main.active_team.registry.task_metrics


def _delegate(identity="Coder", *, call_id="delegate"):
    return call("delegate_task", _brief(identity), call_id=call_id)


def test_a_stopped_turn_still_closes_its_record(tmp_path):
    async def go():
        with FakeResponses() as fake:
            engine = make_engine(tmp_path, fake)
            main = await engine.open_new(tmp_path / "project", model="gpt-6.1-sol")
            main.team.enable(POLICY)
            fake.script([("hold", "main"), *say("Never shown.")])
            try:
                assert main.send_prompt("Inspect")
                await until(lambda: len(fake.requests) == 1)
                await main.interrupt()
                await until(lambda: main.current_turn is None)
                (task,) = _tasks(main)
                assert (
                    task["main"]["runs"] == 1
                    and not task["experts"]
                    and main.active_team.metrics.active is None
                )
                fake.release("main")
                fake.script(say("Second turn."))
                assert main.send_prompt("Again")
                await finish_turn(main)
                assert len(_tasks(main)) == 2
            finally:
                fake.release("main")
                await engine.close_all()

    asyncio.run(go())


def test_finished_tasks_are_capped_and_survive_a_reload(tmp_path):
    registry = FusionRegistry(tmp_path, POLICY)
    recorder = Recorder()
    for index in range(RETAINED_TASKS + 5):
        recorder.begin(f"task-{index}")
        recorder.main(10, 0.5)
        registry.record_task(recorder.finish())
    assert (
        len(registry.task_metrics) == RETAINED_TASKS
        and registry.task_metrics[0]["task_id"] == "task-5"
    )
    assert (
        FusionRegistry.from_json(tmp_path, registry.to_json()).task_metrics == registry.task_metrics
    )
    damaged = registry.to_json()
    damaged["metrics"] = [*damaged["metrics"][:2], {"task_id": "no figures"}, "junk"]
    assert [
        task["task_id"] for task in FusionRegistry.from_json(tmp_path, damaged).task_metrics
    ] == ["task-5", "task-6"]
    older = {key: value for key, value in registry.to_json().items() if key != "metrics"}
    assert FusionRegistry.from_json(tmp_path, older).task_metrics == []
