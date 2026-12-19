# --------------------------------------------------------------------------
# Info      :   Verify whole-plan settlement against actual immutable ledger receipts.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-09
# Guide     :   Run with the managed test runner; all files belong to this run.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import asyncio
from types import SimpleNamespace

from core.fusion.task.task_get_result import record_result
from core.fusion.turn.flow import TurnFlow
from tests.test_fusion_detail_flow import proposal
from tests.test_fusion_v12_contract import _Driver, _api, _formal, _queue


def test_complex_settlement_needs_exact_read_and_current_versioned_write(tmp_path):
    async def run():
        api = _api(tmp_path / "orders.db", _Driver())
        api.stopped = False
        api.project, api.plan_quality = tmp_path, lambda: 50
        (tmp_path / "design.txt").write_text("inventory = 4", encoding="utf-8")
        turn = SimpleNamespace(id=api.user_turn)
        team = SimpleNamespace(declarations=SimpleNamespace(state=lambda t: {"intent": "execute"}))
        flow = TurnFlow(SimpleNamespace(active_team=team, current_turn=turn), api)
        code, plan = await api.plan_init("Report", proposal(5))
        assert code == 0 and plan["complexity"]["complex"]
        flow.accepted(SimpleNamespace(name="plan_init", args={}), [code, plan])
        ident = plan["tasks"][0]["task_id"]
        assert flow.completion_problem()
        ticket = _queue(api, ident)
        assert await api.task_push(ident) == 0
        path = tmp_path / "report.txt"
        path.write_text("4", encoding="utf-8")
        record_result(
            api, ticket, {**_formal("completed"), "completed": ["create_file report.txt"]}
        )
        assert "unread formal result" in flow.completion_problem()
        flow.read.add((ident, 1))
        assert flow.completion_problem()
        call = SimpleNamespace(name="task_get_result", args={"task_id": ident, "run_turn": 0})
        receipt = api.task_get_result(**call.args)
        assert receipt[0] == 0
        flow.accepted(call, receipt)
        assert not flow.completion_problem()
        path.write_text("40", encoding="utf-8")
        assert "report.txt" in flow.completion_problem()
        path.write_text("4", encoding="utf-8")
        with api.store.transaction(write=True) as db:
            db.execute("UPDATE contract_receipts SET version='previous'")
        assert flow.completion_problem()

    asyncio.run(run())
