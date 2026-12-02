# --------------------------------------------------------------------------
# Info      :   Simulate a durable native provider across Fusion service crashes.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Run only on directories provisioned by the managed test fixture.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Synthetic subprocess for the before/after native dispatch crash boundary."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

from desktop.core.fusion.job_store import Binding, JobStore, Observation, Ticket
from desktop.core.fusion.plan_init import plan_view
from desktop.core.fusion.protocol import FusionProtocol
from desktop.core.fusion.task_get_result import record_result
from desktop.core.fusion.task_push import capture
from tests.test_fusion_v12_contract import _Driver, _formal


class _Peer(_Driver):
    """Write the native accepted receipt independently of the Fusion ledger."""

    def __init__(self, folder: Path, crash: str) -> None:
        super().__init__()
        self.folder, self.crash = folder, crash

    def _receipt(self, ticket: Ticket) -> Path:
        return self.folder / f"native-{ticket.task}-{ticket.generation}.json"

    async def start(self, ticket, task):
        if self.crash == "before_send":
            os._exit(23)
        binding = await super().start(ticket, task)
        with self._receipt(ticket).open("x", encoding="utf-8") as handle:
            json.dump([binding.professor_id, binding.session_id], handle)
            handle.flush()
            os.fsync(handle.fileno())
        if self.crash == "after_send":
            os._exit(23)
        return binding

    async def observe(self, ticket, binding):
        path = self._receipt(ticket)
        if not path.exists():
            return Observation("absent")
        return Observation("running", Binding(*json.loads(path.read_bytes())))


async def _scenario(folder: Path, action: str) -> int:
    driver = _Peer(folder, action)
    ledger = JobStore(folder / "work-orders.sqlite")
    api = FusionProtocol(ledger, driver, owner="demo", user_turn="next" if action == "recover" else "first")
    manifest = folder / "test-binding.json"
    if action != "recover":
        code, plan = await api.plan_init("Inspect a synthetic project")
        assert code == 0
        task = plan["tasks"][0]["task_id"]
        assert api.task_join(task) == 0 and api.task_budget(task, 1)[0] == 0
        ticket = capture(api, task)
        manifest.write_text(json.dumps([plan["plan_id"], task, ticket.generation]), encoding="utf-8")
        assert await api.task_push(task) == 0
        if action == "paused_requeued":
            assert record_result(api, ticket, _formal("paused")) == 0
            assert api.task_join(task) == 0
            assert api.task_budget(task, 0, api.task_get_result(task, 0)[1])[0] == 0
            return 24
        return 23  # This path exits after committing the start, before settlement.
    plan_id, task, generation = json.loads(manifest.read_bytes())
    prior = Ticket(task, generation)
    paused = api.task_get_result(task, 0)
    assert await api.resume(0, plan_id) == 0
    with ledger.transaction() as db:
        successor = plan_view(db, "demo", plan_id)["successor"]
        assert successor
    replay = await api._deliver(prior)
    if not driver._receipt(prior).exists():
        assert replay[0] == 409
        assert api.task_join(task) == 0
        assert api.task_budget(task, 1)[0] == 0
        assert await api.task_push(task) == 0
    else:
        assert replay == 0 and not driver.starts
    if paused[0] == 0:
        obsolete = await api._deliver(Ticket(task, generation + 1))
        assert obsolete[0] == 409 and not driver.starts
        assert api.task_get_result(task, 1)[0] == 404
    assert await api.task_push(task) == 0
    assert await api.task_push(task) == 0
    if paused[0] == 0:
        assert api.task_get_result(task, 0) == paused
        assert api.task_get_result(task, 1)[0] == 409
        assert api.task_get_result(task, 2)[0] == 404
    else:
        assert api.task_get_result(task, 0)[0] == 409
        assert api.task_get_result(task, 1)[0] == 404
    return 0


def main() -> int:
    """Use one explicitly selected fixture directory and mode."""

    return asyncio.run(_scenario(Path(sys.argv[1]), sys.argv[2]))


if __name__ == "__main__":
    raise SystemExit(main())
