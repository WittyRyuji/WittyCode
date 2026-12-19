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
from core.session.turn.record import Turn
from core.session.view.observe import TurnObserver


def test_only_a_current_plan_or_permission_can_end_an_observation_early():
    turn = Turn("t1")
    ctl = SimpleNamespace(
        execution=None, current_turn=turn, slot=SimpleNamespace(mode="auto"), proposed_plan=None
    )
    tools = SimpleNamespace(recovery_pause=None)
    watch = TurnObserver(ctl, tools, turn)
    # A single session does not even need a parent. Historical expert reports are not a stop signal.
    assert watch.finish_requested() == ""
    stale = SimpleNamespace(
        report_runs={"worker": SimpleNamespace(accepted=True)},
        observer_runs={"worker": SimpleNamespace(report="stopped")},
    )
    ctl.session_id, ctl.fusion_parent = "worker", SimpleNamespace(active_team=stale)
    assert watch.finish_requested() == ""
    tools.recovery_pause = lambda: True
    assert watch.finish_requested() == "permission"
    ctl.slot.mode, ctl.proposed_plan = PLAN, {"id": "proposed"}
    assert watch.finish_requested() == "plan"
    ctl.current_turn = Turn("next")
    assert watch.finish_requested() == ""


def test_native_full_snapshots_keep_candidate_staging_and_replace_published_text():
    from tests.transcript_support import Transcript
    from core.session.turn.record import TextBlockView

    turn, transcript = Turn("native-turn"), Transcript()
    ctl = SimpleNamespace(
        execution=None,
        current_turn=turn,
        live_turn=lambda: turn,
        transcript=transcript,
        saved=SimpleNamespace(items=[]),
        active_team=None,
        checkpoints=SimpleNamespace(schedule=lambda: None),
        changed=lambda: None,
        model_progress=lambda: None,
    )
    watch = TurnObserver(ctl, SimpleNamespace(), turn, candidate=True)
    watch.message_snapshot("answer", "text", "obsolete", streaming=True)
    watch.message_snapshot("answer", "text", "")
    watch.release_answer()
    assert not ctl.saved.items and not turn.blocks
    watch.message_snapshot("answer", "text", "replacement", streaming=True)
    assert not turn.blocks
    watch.release_answer()
    (block,) = [block for block in turn.blocks if isinstance(block, TextBlockView)]
    assert block.text == "replacement" and block.streaming
    watch.message_snapshot("answer", "text", "final answer")
    assert block.text == "final answer" and not block.streaming
    watch.message_snapshot("answer", "text", "")
    assert not turn.blocks and not ctl.saved.items
