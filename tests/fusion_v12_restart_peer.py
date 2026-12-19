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

from core.fusion.task.types import Binding, Observation
from core.fusion.task.job_store import JobStore, Ticket
from core.fusion.plan.plan_init import plan_view
from core.fusion.task.protocol import FusionProtocol
from core.fusion.task.task_get_result import record_result
from core.fusion.task.task_push import Delivery, capture
from tests.test_fusion_v12_contract import _Driver, _formal


class _Peer(_Driver):
    """Write the native accepted receipt independently of the Fusion ledger."""

    def __init__(self, folder: Path, crash: str) -> None:
        super().__init__()
        self.folder, self.crash = folder, crash

    def _receipt(self, ticket: Ticket) -> Path:
        return self.folder / f"native-{ticket.task}-{ticket.generation}.json"

    async def start(self, delivery: Delivery, task):
        if self.crash == "before_send":
            os._exit(23)
        if self.crash == "after_fence":
            delivery.begin(Binding("demo-expert", f"demo-{delivery.ticket.task}"))
            os._exit(23)
        binding = await super().start(delivery, task)
        with self._receipt(delivery.ticket).open("x", encoding="utf-8") as handle:
            json.dump([binding.professor_id, binding.session_id], handle)
            handle.flush()
            os.fsync(handle.fileno())
        if self.crash == "after_send":
            os._exit(23)
        return binding

    async def observe(self, ticket, binding):
        path = self._receipt(ticket)
        if not path.exists():
            return Observation("unknown")
        observed = Binding(*json.loads(path.read_bytes()))
        assert binding == observed, "the native destination was durable before delivery"
        return Observation("running", observed)


async def _scenario(folder: Path, action: str) -> int:
    driver = _Peer(folder, action)
    ledger = JobStore(folder / "work-orders.sqlite")
    api = FusionProtocol(
        ledger, driver, owner="demo", user_turn="next" if action == "recover" else "first"
    )
    manifest = folder / "test-binding.json"
    if action != "recover":
        code, plan = await api.plan_init("Inspect a synthetic project")
        assert code == 0
        task = plan["tasks"][0]["task_id"]
        assert api.task_join(task) == 0 and api.task_budget(task, 1)[0] == 0
        ticket = capture(api, task)
        manifest.write_text(
            json.dumps([plan["plan_id"], task, ticket.generation, action]), encoding="utf-8"
        )
        assert await api.task_push(task) == 0
        if action == "paused_requeued":
            assert record_result(api, ticket, _formal("paused")) == 0
            assert api.task_join(task) == 0
            assert api.task_budget(task, 0, api.task_get_result(task, 0)[1])[0] == 0
            return 24
        return 23  # This path exits after committing the start, before settlement.
    plan_id, task, generation, interruption = json.loads(manifest.read_bytes())
    prior = Ticket(task, generation)
    if interruption == "after_fence":
        assert (await api.resume(0, plan_id))[0] == 409
        assert (await api._deliver(prior))[0] == 409
        assert api.task_get_result(task, 0)[0] == 404
        assert not driver.starts
        with ledger.transaction() as db:
            assert plan_view(db, "demo", plan_id)["held"]
        return 0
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
