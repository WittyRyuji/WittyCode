# --------------------------------------------------------------------------
# Info      :   Exercise the Fusion V1.2 work-order contract independently.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Native requests are counted by a fixture, never sent to a model.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Work-order contracts measured through public receipts and durable native counts."""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import os
import shlex
import re
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from core.fusion.task.types import Binding, Observation
from core.fusion.task.job_store import DomainError, JobStore, Ticket, task_of
from core.fusion.plan.plan_init import plan_view
from core.fusion.task.protocol import FusionProtocol
from core.fusion.task.task_get_result import record_result
from core.fusion.task.task_push import Delivery, capture, commit_start
from core.tool.shell import run_shell
from tests.test_fusion_detail_flow import proposal


def test_order_repairs_stay_on_the_model_channel_and_preserve_the_v12_status():
    from core.fusion.errors import WittyFusionError
    from desktop.localization.messages import message

    repair = "User limit tokens: remaining private task text"
    error = DomainError("fusion.order.user_limit", model_message=repair, receipt_code=409)
    assert isinstance(error, WittyFusionError)
    assert error.receipt() == [409, repair]
    assert str(error) == "fusion.order.user_limit"
    assert error.to_payload(message) == {
        "ErrorCode": 429,
        "ErrorMsg": message("error.fusion.order.user_limit"),
        "ErrorDetail": "",
    }
    assert repair not in str(error.to_payload())


class _Driver:
    """Count each dispatch and independently simulate authoritative native observations."""

    def __init__(self) -> None:
        self.allowance = 80
        self.input_version = 0
        self.starts: list[Ticket] = []
        self.usages: list[dict[str, int]] = []
        self.observations: dict[Ticket, Observation] = {}
        self.crash_after_send = False
        self.ids = ("a", "b")

    async def draft(self, goal: str, constraints: Any) -> object:
        return {"tasks": [{"id": name, "goal": goal} for name in self.ids]}

    def estimate(self, task, previous, used):
        self.usages.append(dict(used))
        return {"seconds": 30 + self.input_version, "tokens": 0}

    def conditions(self, task):
        return self.input_version

    def authorize(self, task, estimated):
        return estimated["seconds"] <= self.allowance

    def checkpoint_valid(self, result):
        return result.get("checkpoint") == "native-checkpoint"

    async def start(self, delivery: Delivery, task: dict[str, Any]) -> Binding:
        ticket = delivery.ticket
        assert ticket not in self.starts
        assert task["task_id"] == ticket.task
        binding = Binding("demo-expert", f"demo-{ticket.task}")
        delivery.begin(binding)
        self.starts.append(ticket)
        self.observations[ticket] = Observation("running", binding)
        if self.crash_after_send:
            raise TimeoutError
        return binding

    async def observe(self, ticket, binding):
        return self.observations.get(ticket, Observation("unknown"))


def _api(path: Path, driver: _Driver, *, turn="first", notify=None) -> FusionProtocol:
    return FusionProtocol(
        JobStore(path), driver, owner="synthetic-session", user_turn=turn, notify=notify
    )


async def _plan(api: FusionProtocol) -> tuple[str, str, str]:
    code, plan = await api.plan_init("Inspect a synthetic inventory")
    assert code == 0 and plan["state"] == "planning"
    one, two = [task["task_id"] for task in plan["tasks"]]
    assert re.fullmatch(r"[A-Za-z0-9]{16}", plan["plan_id"])
    return plan["plan_id"], one, two


def _get_plan(api: FusionProtocol, plan_id: str) -> dict[str, Any]:
    with api.store.transaction() as db:
        return plan_view(db, api.owner, plan_id)


def _error(receipt: Any, code: int) -> None:
    assert isinstance(receipt, list) and receipt[0] == code
    assert isinstance(receipt[1], str) and receipt[1].strip()


def _formal(outcome: str, *, checkpoint: str | None = "native-checkpoint") -> dict[str, Any]:
    return {
        "outcome": outcome,
        "reason": "Synthetic observation",
        "usage": {"tokens": 7},
        "completed": ["inventory read"],
        "remaining": ["compare totals"],
        "checkpoint": checkpoint,
    }


def _queue(api: FusionProtocol, task: str) -> Ticket:
    assert api.task_join(task) == 0
    assert api.task_budget(task, 1, {"not used": "ignored for an initial run"})[0] == 0
    return capture(api, task)


def test_order_seat_survives_amendment_takeover_and_revocation(tmp_path) -> None:
    from dataclasses import replace

    from core.fusion.team.policy import Policy
    from core.fusion.task.work_policy import RuntimeWorkPolicy

    async def scenario():
        policy = Policy("devin:lead", ("api:first", "api:second"), "chatgpt:light")
        fixed = RuntimeWorkPolicy(lambda: policy, None)
        driver = _Driver()
        driver.place, driver.authorize = fixed.place, fixed.authorize
        path = tmp_path / "ledger.sqlite"
        api = _api(path, driver)
        plan, first, second = await _plan(api)
        driver.ids = ("b", "a", "c")
        code, amended = await api.plan_init("Amend without reseating", plan_id=plan)
        assert code == 0
        assert all("placement" not in item for item in amended["tasks"])
        for task in (first, second):
            assert api.task_join(task) == 0
        later = _api(path, driver, turn="next")
        assert await later.resume(0, plan) == 0
        with later.store.transaction() as db:
            assert [
                tuple(row)
                for row in db.execute(
                    "SELECT t.name,s.seat,s.model FROM tasks t JOIN order_seats s ON s.task=t.id ORDER BY t.name"
                )
            ] == [("a", "L2", "api:first"), ("b", "L3", "chatgpt:light"), ("c", "L2", "api:second")]
        policy = replace(policy, workers=("api:second",), reasoning={"light:chatgpt:light": "low"})
        for task in (first, second):
            assert (
                later.task_budget(task, 1)[0] == 0
            )  # A new estimate cannot grant a different seat or effort.
            _error(await later.task_push(task), 409)
        assert not driver.starts
        with later.store.transaction() as db:
            assert not db.execute("SELECT 1 FROM delivery_bindings").fetchone()

    asyncio.run(scenario())


def test_v12_public_signatures_independent_join_and_notification_levels(tmp_path) -> None:
    required = {
        "plan_init": ["goal", "constraints", "plan_id", "preview"],
        "task_join": ["task_id"],
        "task_budget": ["task_id", "is_newrun", "last_run_result"],
        "task_push": ["task_id"],
        "resume": ["typeid", "id"],
        "task_get_result": ["task_id", "run_turn"],
    }

    async def scenario() -> None:
        notices: list[dict] = []
        driver = _Driver()
        api = _api(tmp_path / "ledger.sqlite", driver, notify=notices.append)
        methods = {
            n: list(inspect.signature(getattr(api, n)).parameters)
            for n in dir(api)
            if not n.startswith("_") and inspect.ismethod(getattr(api, n))
        }
        assert methods == required
        plan, a, b = await _plan(api)
        assert driver.starts == []
        code, changed = await api.plan_init("Inspect the same inventory again", plan_id=plan)
        assert code == 0 and changed["plan_id"] == plan
        assert [t["task_id"] for t in changed["tasks"]] == [a, b]
        _error(await api.task_push(a), 409)
        _error(api.task_join("bad"), 400)
        _error(api.task_join("X" * 16), 404)
        _error(api.task_budget(a, 3), 400)
        _error(api.task_get_result(a, True), 400)
        _error(await api.resume(2, plan), 400)
        # A failed B enqueue does not make A wait. Inject a real SQL refusal for B only.
        with api.store.transaction(write=True) as db:
            db.execute(f"""CREATE TRIGGER fail_b BEFORE INSERT ON dispatch WHEN new.task='{b}'
                            BEGIN SELECT RAISE(ABORT, 'fixture refusal'); END;""")
        _error(api.task_join(b), 500)
        first = _queue(api, a)
        assert await api.task_push(a) == 0
        _error(api.task_get_result(a, 0), 409)
        with api.store.transaction(write=True) as db:
            db.execute("DROP TRIGGER fail_b")
        second = _queue(api, b)
        assert await api.task_push(b) == 0 and await api.task_push(a) == 0
        assert driver.starts == [first, second]
        assert record_result(api, first, _formal("failed")) == 0
        assert api.task_get_result(a, 0) == [
            0,
            {
                "task_id": a,
                "run_turn": 0,
                **_formal("failed"),
                "usage": {"tokens": 7, "tokens_known": 0, "approval_seconds": 0},
            },
        ]
        assert _get_plan(api, plan)["state"] == "active", "execution is not acceptance"
        assert [p["event"] for p in notices].count("plan_active") == 1
        for event in notices:
            expected_ids = {"plan_id"}
            if event["event"].startswith(("task_", "turn_")):
                expected_ids.add("task_id")
            if event["event"].startswith("turn_"):
                expected_ids.add("run_turn")
            if event["event"] == "turn_ended":
                expected_ids.add("status")
            assert set(event) - {"event"} == expected_ids

    asyncio.run(scenario())


def test_broken_notice_listener_cannot_revoke_a_committed_turn(tmp_path) -> None:
    received = []

    def broken_listener(event):
        received.append(event["event"])
        raise RuntimeError("listener disconnected")

    async def scenario():
        path = tmp_path / "ledger.sqlite"
        driver = _Driver()
        api = _api(path, driver, notify=broken_listener)
        _, task, _ = await _plan(api)
        ticket = _queue(api, task)
        assert await api.task_push(task) == 0
        assert record_result(api, ticket, _formal("completed")) == 0
        reopened = _api(path, driver)
        code, result = reopened.task_get_result(task, 0)
        assert code == 0 and result["outcome"] == "completed"
        assert driver.starts == [ticket]
        assert received == [
            "plan_ready",
            "task_queued",
            "plan_active",
            "turn_started",
            "turn_ended",
        ]

    asyncio.run(scenario())


def test_report_text_cannot_finish_a_running_ticket_or_replace_its_formal_result(tmp_path) -> None:
    from core.fusion.task.job_store import DomainError

    async def scenario():
        notices, driver = [], _Driver()
        api = _api(tmp_path / "ledger.sqlite", driver, notify=notices.append)
        _, task, other = await _plan(api)
        ticket = _queue(api, task)
        assert await api.task_push(task) == 0
        with pytest.raises(DomainError):
            record_result(
                api, ticket, {"status": "done", "summary": "Claimed success", "ratings": []}
            )
        _error(api.task_get_result(task, 0), 409)
        assert not any(n["event"] == "turn_ended" for n in notices)
        facts = _formal("completed")
        assert record_result(api, ticket, facts) == record_result(api, ticket, facts) == 0
        with pytest.raises(DomainError):
            record_result(api, ticket, _formal("failed"))
        assert api.task_get_result(task, 0) == [
            0,
            {
                "task_id": task,
                "run_turn": 0,
                **facts,
                "usage": {"tokens": 7, "tokens_known": 0, "approval_seconds": 0},
            },
        ]
        _error(api.task_get_result(other, 0), 404)
        assert len([n for n in notices if n["event"] == "turn_ended"]) == 1
        assert driver.starts == [ticket]

    asyncio.run(scenario())


def test_takeover_blocks_all_dispatch_and_discards_an_unstarted_old_batch(tmp_path) -> None:
    async def scenario() -> None:
        driver = _Driver()
        path = tmp_path / "ledger.sqlite"
        old = _api(path, driver)
        plan, a, b = await _plan(old)
        initial = _queue(old, a)
        unused = _queue(old, b)
        driver.crash_after_send = True
        _error(await old.task_push(a), 1)
        # A new service instance cannot assume its internal memory knows what reached the provider.
        new = _api(path, driver, turn="continued")
        driver.observations[initial] = Observation("unknown")
        _error(await new.resume(0, plan), 409)
        _error(await new.task_push(b), 409)
        assert driver.starts == [initial]
        assert _get_plan(new, plan)["successor"] is None and _get_plan(new, plan)["held"]
        driver.observations[initial] = Observation("running", Binding("demo-expert", f"demo-{a}"))
        assert await new.resume(0, plan) == 0
        successor = _get_plan(new, plan)["successor"]
        assert _get_plan(new, plan)["state"] == "superseded" and successor != plan
        assert await new.resume(0, plan) == 0 and _get_plan(new, plan)["successor"] == successor
        assert {t["task_id"] for t in _get_plan(new, successor)["tasks"]} == {a, b}
        assert driver.starts == [initial], "running execution was reattached, not repeated"
        assert await new._deliver(initial) == 0
        _error(await new._deliver(unused), 409)
        driver.crash_after_send = False
        assert await new.task_push(b) == 0 and await new.task_push(b) == 0
        assert driver.starts == [initial, capture(new, b)]

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "crash",
    ["before_send", "after_fence", "after_send", "after_commit", "paused_requeued"],
)
def test_real_process_restart_never_replays_the_native_start(tmp_path, crash: str) -> None:
    """Kill the fixture on each side of native and ledger acceptance, then restart it."""

    prefix = [sys.executable, "-B", "-m", "tests.fusion_v12_restart_peer", str(tmp_path)]
    initial = subprocess.run([*prefix, crash], capture_output=True, timeout=20)
    paused = crash == "paused_requeued"
    assert initial.returncode == (24 if paused else 23), initial.stderr.decode(errors="replace")
    resumed = subprocess.run([*prefix, "recover"], capture_output=True, timeout=20)
    assert resumed.returncode == 0, resumed.stderr.decode(errors="replace")
    starts = {"after_fence": 0, "paused_requeued": 2}.get(crash, 1)
    assert len(list(tmp_path.glob("native-*.json"))) == starts


def test_late_start_receipt_cannot_confirm_a_different_binding_after_reconciliation(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        delivered, release = asyncio.Event(), asyncio.Event()

        class ConflictingDriver(_Driver):
            async def start(self, delivery: Delivery, task: dict[str, Any]) -> Binding:
                await super().start(delivery, task)
                delivered.set()
                await release.wait()
                return Binding("demo-expert", "different-native-session")

        driver = ConflictingDriver()
        api = _api(tmp_path / "ledger.sqlite", driver)
        plan, a, b = await _plan(api)
        first = _queue(api, a)
        _queue(api, b)
        sending = asyncio.create_task(api.task_push(a))
        try:
            await asyncio.wait_for(delivered.wait(), 2)
            assert await api.resume(0, plan) == 0
        finally:
            release.set()
        _error(await sending, 409)
        assert _get_plan(api, plan)["held"]
        _error(await api.task_push(b), 409)
        assert driver.starts == [first]
        assert _get_plan(api, plan)["tasks"][0]["session_id"] == f"demo-{a}"

    asyncio.run(scenario())


def test_overlapping_write_leases_survive_reopen_until_the_original_delivery_settles(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        root = tmp_path.resolve()
        ledger = root / "ledger.sqlite"

        class Writer(_Driver):
            async def start(self, delivery: Delivery, task: dict[str, Any]) -> Binding:
                ticket = delivery.ticket
                binding = Binding("demo-expert", f"demo-{ticket.task}")
                delivery.begin(binding, writes=(scopes[ticket.task],))
                self.starts.append(ticket)
                return binding

        driver = Writer()
        left = _api(ledger, driver)
        _, a, _ = await _plan(left)
        first = _queue(left, a)
        scopes = {a: root / "inventory"}
        assert await left.task_push(a) == 0

        reopened = FusionProtocol(JobStore(ledger), driver, owner="other-main", user_turn="first")
        _, b, c = await _plan(reopened)
        second, separate = _queue(reopened, b), _queue(reopened, c)
        scopes.update({b: root / "inventory" / "item", c: root / "inventory-other"})
        _error(await reopened.task_push(b), 409)
        assert driver.starts == [first]
        assert reopened.task_get_result(b, 0)[0] == 404
        assert await reopened.task_push(c) == 0
        assert record_result(left, first, _formal("completed")) == 0
        retry = _queue(reopened, b)
        assert retry.generation > second.generation
        assert await reopened.task_push(b) == 0 and driver.starts == [first, separate, retry]

    asyncio.run(scenario())


@pytest.mark.parametrize("acknowledged", [False, True])
def test_cancelling_the_push_waiter_holds_only_an_unconfirmed_delivery(
    tmp_path: Path,
    *,
    acknowledged: bool,
) -> None:
    async def scenario() -> None:
        waiting, release = asyncio.Event(), asyncio.Event()

        class DelayedAcknowledgement(_Driver):
            async def start(self, delivery: Delivery, task: dict[str, Any]) -> Binding:
                binding = await super().start(delivery, task)
                if delivery.ticket == first:
                    if acknowledged:
                        delivery.accept(binding)
                    waiting.set()
                    await release.wait()
                return binding

        driver = DelayedAcknowledgement()
        api = _api(tmp_path / "ledger.sqlite", driver)
        plan, a, b = await _plan(api)
        first, second = _queue(api, a), _queue(api, b)
        sender = asyncio.create_task(api.task_push(a))
        try:
            await asyncio.wait_for(waiting.wait(), 2)
            assert sender.cancel()
            with pytest.raises(asyncio.CancelledError):
                await sender
        finally:
            release.set()
            await asyncio.gather(sender, return_exceptions=True)
        assert _get_plan(api, plan)["held"] is not acknowledged
        if acknowledged:
            _error(api.task_get_result(a, 0), 409)
            assert await api.task_push(a) == 0
            assert await api.task_push(b) == 0
            assert driver.starts == [first, second]
        else:
            _error(api.task_get_result(a, 0), 404)
            _error(await api.task_push(a), 409)
            _error(await api.task_push(b), 409)
            assert driver.starts == [first]

    asyncio.run(scenario())


def test_takeover_fences_an_old_sender_that_has_not_entered_native_delivery(tmp_path: Path) -> None:
    async def scenario() -> None:
        preparing, release = asyncio.Event(), asyncio.Event()

        class DelayedDriver(_Driver):
            async def start(self, delivery, task):
                preparing.set()
                await release.wait()
                return await super().start(delivery, task)

            async def observe(self, ticket, binding):
                pytest.fail("an attempt fenced before delivery does not require a provider query")

        ledger = tmp_path / "ledger.sqlite"
        driver = DelayedDriver()
        old = _api(ledger, driver)
        plan, task, _ = await _plan(old)
        previous = _queue(old, task)
        send = asyncio.create_task(old.task_push(task))
        try:
            await asyncio.wait_for(preparing.wait(), 2)
            new = _api(ledger, driver, turn="next")
            assert await new.resume(0, plan) == 0
            assert _get_plan(new, plan)["state"] == "superseded"
            assert not driver.starts
        finally:
            release.set()
            refused = await asyncio.wait_for(send, 2)
        _error(refused, 409)
        assert not driver.starts
        assert new.task_get_result(task, 0)[0] == 404
        current = _queue(new, task)
        assert current.generation > previous.generation
        assert await new.task_push(task) == 0 and driver.starts == [current]

    asyncio.run(scenario())


@pytest.mark.parametrize("reserved", [False, True])
def test_same_turn_replan_can_restore_an_unstarted_task_without_reviving_old_delivery(
    tmp_path: Path,
    *,
    reserved: bool,
) -> None:
    async def scenario() -> None:
        preparing, release = asyncio.Event(), asyncio.Event()

        class DelayedDriver(_Driver):
            async def start(self, delivery: Delivery, task: dict[str, Any]) -> Binding:
                if delivery.ticket == old:
                    preparing.set()
                    await release.wait()
                return await super().start(delivery, task)

        driver = DelayedDriver()
        api = _api(tmp_path / "ledger.sqlite", driver)
        plan, a, b = await _plan(api)
        old = _queue(api, b)
        deliver_old = api.task_push(b)
        sending = asyncio.create_task(deliver_old) if reserved else None
        try:
            if reserved:
                await asyncio.wait_for(preparing.wait(), 2)
            driver.ids = ("a",)
            code, removed = await api.plan_init("Only inspect the first item", plan_id=plan)
            assert code == 0 and removed["plan_id"] == plan
            _error(api.task_join(b), 409)

            driver.ids = ("a", "b")
            code, added = await api.plan_init("Inspect both items with updated scope", plan_id=plan)
            assert code == 0 and added["plan_id"] == plan
            assert [item["task_id"] for item in added["tasks"]] == [a, b]
            updated = _queue(api, b)
            assert updated.generation > old.generation
        finally:
            release.set()
            refused = await asyncio.wait_for(sending if sending is not None else deliver_old, 2)
        _error(refused, 409)
        assert not driver.starts
        assert await api.task_push(b) == 0 and driver.starts == [updated]
        record_result(api, updated, _formal("cancelled"))

        # A formal cancellation is not ordinary replanning; its execution cannot be reused.
        _error(await api.plan_init("Change an executed task", plan_id=plan), 409)
        assert api.task_get_result(b, 0)[1]["outcome"] == "cancelled"

    asyncio.run(scenario())


def test_resume_rejects_stale_or_foreign_result_and_keeps_historical_turns(tmp_path) -> None:
    async def scenario() -> None:
        driver = _Driver()
        api = _api(tmp_path / "ledger.sqlite", driver)
        _, a, b = await _plan(api)
        first, wrong = _queue(api, a), _queue(api, b)
        for task, ticket in ((a, first), (b, wrong)):
            assert await api.task_push(task) == 0
            assert record_result(api, ticket, _formal("paused")) == 0
        _, paused = api.task_get_result(a, 0)
        _error(api.task_budget(a, 0), 400)
        _error(api.task_budget(a, 0, api.task_get_result(b, 0)[1]), 409)
        _error(api.task_budget(a, 0, {**paused, "reason": "changed"}), 409)
        assert api.task_budget(a, 0, paused)[0] == 0
        assert driver.usages[-1] == {"tokens": 7}
        assert await api.resume(1, a) == 0
        latest = capture(api, a)
        assert latest != first
        assert record_result(api, latest, _formal("paused", checkpoint="invalid")) == 1
        assert api.task_get_result(a, 0) == [0, paused]
        _error(api.task_budget(a, 0, paused), 409)
        _error(await api.resume(1, a), 409)
        assert driver.starts == [first, wrong, latest]
        assert api.task_get_result(a, 1)[1]["checkpoint"] == "invalid"

    asyncio.run(scenario())


def test_a_refusal_raised_mid_read_leaves_the_ledger_writable(tmp_path) -> None:
    store = JobStore(tmp_path / "ledger.sqlite")
    with store.transaction(write=True) as db:
        db.executemany(
            "INSERT INTO plans(id,owner,user_turn,goal,constraints_json,state) "
            "VALUES(?,'owner','turn','goal','{}','planning')",
            [("one",), ("two",), ("three",)],
        )

    def refuse_while_reading(db: sqlite3.Connection) -> None:
        rows = db.execute("SELECT id FROM plans")  # A named read, as a lease check holds it.
        for _row in rows:
            raise DomainError("fusion.order.writable", model_message="refused while reading")

    with pytest.raises(DomainError) as refused:
        with store.transaction(write=True) as db:
            db.execute("UPDATE plans SET held=1")
            refuse_while_reading(db)
    # The refusal itself comes back, its change is undone, and its traceback (whose frame still
    # holds the read) does not keep the file locked for the next writer.
    assert refused.value.code == 409
    other = sqlite3.connect(store.path, timeout=0.5, isolation_level=None)
    try:
        other.execute("BEGIN IMMEDIATE")
        assert other.execute("SELECT sum(held) FROM plans").fetchone()[0] == 0
        other.execute("UPDATE plans SET held=0")
        other.execute("COMMIT")
    finally:
        other.close()


async def write_with_shell(root, path, expression):
    args = [
        sys.executable,
        "-c",
        f"from pathlib import Path; Path('{path}').write_bytes({expression})",
    ]
    command = "& " + subprocess.list2cmdline(args) if os.name == "nt" else shlex.join(args)
    output, code, timed_out, aborted = await run_shell(command, root, 30)
    assert (code, timed_out, aborted) == (0, False, False), output


@pytest.mark.parametrize("state", ["new", "changed", "unchanged"])
def test_baseline_and_content_changes_determine_shell_delivery(tmp_path, state):
    async def run():
        api = _api(tmp_path / "orders.db", _Driver())
        api.project, api.plan_quality = tmp_path, lambda: 50
        (tmp_path / "design.txt").write_text("inventory = 4", encoding="utf-8")
        path = tmp_path / "report.txt"
        if state != "new":
            path.write_bytes(b"before")
        code, plan = await api.plan_init("Report", proposal(5))
        assert code == 0 and plan["complexity"]["complex"]
        task = plan["tasks"][0]["task_id"]
        ticket = _queue(api, task)
        assert await api.task_push(task) == 0
        with api.store.transaction() as db:
            row = db.execute("SELECT * FROM delivery_baseline WHERE task=?", (task,)).fetchone()
            assert (row["generation"], row["path"], row["sha256"]) == (
                ticket.generation,
                "report.txt",
                None if state == "new" else hashlib.sha256(b"before").hexdigest(),
            )
        expression = "b'before'" if state == "unchanged" else "b'x' * (9 * 1024 * 1024)"
        await write_with_shell(tmp_path, "report.txt", expression)
        record_result(
            api, ticket, {**_formal("completed"), "completed": ["shell generated report"]}
        )
        with api.store.transaction() as db:
            receipt = db.execute(
                "SELECT artifacts FROM contract_receipts WHERE task=?", (task,)
            ).fetchone()
        artifacts = json.loads(receipt[0])
        expected = (
            {}
            if state == "unchanged"
            else {"report.txt": hashlib.sha256(path.read_bytes()).hexdigest()}
        )
        assert artifacts == expected

    asyncio.run(run())


@pytest.mark.parametrize("tool", ["create_file", "edit_file"])
def test_old_dispatch_without_baseline_uses_its_editor_receipt(tmp_path, tool):
    async def run():
        api = _api(tmp_path / "orders.db", _Driver())
        api.project, api.plan_quality = tmp_path, lambda: 50
        (tmp_path / "design.txt").write_text("inventory = 4", encoding="utf-8")
        code, plan = await api.plan_init("Report", proposal(5))
        assert code == 0
        task = plan["tasks"][0]["task_id"]
        ticket = _queue(api, task)
        # A pre-F15 dispatch claimed its binding without recording output baselines.
        with api.store.transaction(write=True) as db:
            db.execute(
                "UPDATE dispatch SET phase='claimed' WHERE task=? AND generation=?",
                (task, ticket.generation),
            )
            commit_start(
                db, task_of(db, api.owner, task), ticket, Binding("legacy", "legacy-session")
            )
            assert db.execute("SELECT COUNT(*) FROM delivery_baseline").fetchone()[0] == 0
        (tmp_path / "report.txt").write_bytes(b"4")
        record_result(api, ticket, {**_formal("completed"), "completed": [tool + " report.txt"]})
        with api.store.transaction() as db:
            receipt = db.execute(
                "SELECT artifacts FROM contract_receipts WHERE task=?", (task,)
            ).fetchone()
        assert json.loads(receipt[0]) == {"report.txt": hashlib.sha256(b"4").hexdigest()}

    asyncio.run(run())
