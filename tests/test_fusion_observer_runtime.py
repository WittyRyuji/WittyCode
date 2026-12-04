# --------------------------------------------------------------------------
# Info      :   Tests of fusion observer runtime.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-19
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import json

import pytest

from desktop.core.fusion import observer
from tests.fake_responses import call, calls, say
from tests.test_fusion_identity_runtime import _brief, _fusion, _output

_ACTIVE = ("drive", "brief", "report", "observer")
pytestmark = pytest.mark.fusion_gates(*_ACTIVE)


def _delegate(call_id="delegate", **kwargs):
    return call("delegate_task", _brief(**kwargs), call_id=call_id)


def _edits(*paths):
    return calls(
        [
            (
                "create_file",
                json.dumps({"file_path": path, "content": "Stock counted."}),
                f"write-{i}",
                f"edit-{i}",
            )
            for i, path in enumerate(paths)
        ]
    )


def _records(main, kind):
    fusion = main._fusion
    return [
        item.record
        for item in fusion.drive.candidates(shared=False, retention=fusion.retention())
        if item.record.kind == kind
    ]


def _events(main, trace):
    return [
        observer.Event(**json.loads(line))
        for line in "".join(
            main._fusion.drive.read(pointer) for pointer in trace.pointers
        ).splitlines()
    ]


def _failed_reads():
    return [
        call("read_file", {"file_path": f"missing-{i}.txt"}, call_id=f"miss-{i}")
        for i in range(observer.STALL_ROUNDS)
    ]


def test_observer_dispatch_uses_current_prompt_without_replacing_verdict_contract(tmp_path):
    from desktop.core.fusion.runtime import ObservedRun
    from desktop.core.harness.command_call import Call, Outcome

    async def go():
        async with _fusion(tmp_path, active=_ACTIVE) as (main, fake):
            main.manager.settings.fusion_observer_judgement = True
            for version in (1, 2):
                text = f"Inspect repeated errors using protocol {version}."
                main._fusion.catalog.update(
                    "Observer", name="Loop monitor", markdown="---\n---\n" + text
                )
                run = ObservedRun(observer.Watch(()))
                yes = say('{"stuck":true,"confidence":0.95}')
                fake.script(yes, yes)
                start = len(fake.requests)
                for i in range(observer.STALL_ROUNDS):
                    probe = Call(str(i), str(i), "read_file", "", {"file_path": f"missing-{i}"})
                    await main._fusion._observe_tool(
                        run, "Check counts.", probe, Outcome("Not found", True), "read"
                    )
                assert run.report and run.report.kind == "stuck"
                requests = fake.requests[start:]
                assert len(requests) == 2
                for request in requests:
                    assert text in str(request["input"]) and not request.get("tools")
                    assert observer.JUDGEMENT_CONTRACT in request["instructions"]

    asyncio.run(go())
