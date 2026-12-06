# --------------------------------------------------------------------------
# Info      :   Verify the observation boundary for live turns and retained Fusion history.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-19
# Guide     :   Exercise the turn observer without a parent runtime or an execution backend.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from types import SimpleNamespace

from core.session.state import PLAN
from core.session.turn import Turn
from desktop.core.session.observe import TurnObserver


def test_only_a_current_plan_or_permission_can_end_an_observation_early():
    turn = Turn("t1")
    ctl = SimpleNamespace(
        execution=None, _turn=turn, slot=SimpleNamespace(mode="auto"), _proposed_plan=None
    )
    tools = SimpleNamespace(recovery_pause=None)
    watch = TurnObserver(ctl, tools, turn)
    # A single session does not even need a parent. Historical expert reports are not a stop signal.
    assert watch.finish_requested() == ""
    stale = SimpleNamespace(
        report_runs={"worker": SimpleNamespace(accepted=True)},
        observer_runs={"worker": SimpleNamespace(report="stopped")},
    )
    ctl.session_id, ctl._fusion_parent = "worker", SimpleNamespace(active_team=stale)
    assert watch.finish_requested() == ""
    tools.recovery_pause = lambda: True
    assert watch.finish_requested() == "permission"
    ctl.slot.mode, ctl._proposed_plan = PLAN, {"id": "proposed"}
    assert watch.finish_requested() == "plan"
    ctl._turn = Turn("next")
    assert watch.finish_requested() == ""
