# --------------------------------------------------------------------------
# Info      :   Validate detached team configuration and usage without restoring an engine.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Only counters from retained experts seed a new execution binding.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import pytest

from core.fusion.team.continuity import RetainedTeam, snapshot
from core.fusion.errors import WittyFusionRestoreError
from core.fusion.team.policy import Policy
from core.fusion.team.registry import FusionRegistry
from core.session.meter.token_count import Tokens
from core.session.meter.token_count import UsageLedger


def test_retained_usage_belongs_to_one_registry_and_never_counts_the_previous_main_again(tmp_path):
    main, worker = "chatgpt:main", "devin:worker"
    registry = FusionRegistry(tmp_path, Policy(main, (worker,), worker, 3))
    expert = registry.assign("src/reports", worker, "worker")
    key = "agent:" + expert.id
    ledger = UsageLedger()
    ledger.seen.update({key: Tokens(12), "self": Tokens(30), key + "other": Tokens(99)})
    ledger.model_seen.update({key + ":" + worker: Tokens(12), "self:" + main: Tokens(30)})
    raw = snapshot(registry, owner="source", main_tokens=30, settings={}, ledger=ledger)
    recovered = RetainedTeam.decode(tmp_path, raw)
    assert recovered.owner == "source" and recovered.main_tokens == 30
    assert recovered.registry is not registry and recovered.registry.policy == registry.policy
    target = UsageLedger()
    recovered.restore_usage(target)
    assert target.seen == {key: Tokens(12)} and target.model_seen == {
        key + ":" + worker: Tokens(12)
    }
    for bad in (
        {"owner": ""},
        {"mainTokens": -1},
        {"settings": []},
        {"seen": {key + "other": Tokens(0).to_json()}},
        {"modelSeen": {key: None}},
    ):
        with pytest.raises(WittyFusionRestoreError):
            RetainedTeam.decode(tmp_path, {**raw, **bad})
    assert registry.calls == 0 and registry.agents[expert.id] is expert


def test_retaining_metrics_keeps_a_disabled_team_disabled(tmp_path):
    import asyncio

    from core.fusion.budget.metrics import Recorder
    from tests.test_fusion_identity_runtime import _fusion

    async def scenario():
        async with _fusion(tmp_path) as (main, _):
            team = main.active_team
            main.team.disable("gpt-6.1-sol", "low")
            assert main.saved.fusion["enabled"] is False
            recorder = Recorder()
            recorder.begin("synthetic-task")
            record = recorder.finish()
            team._retain_task(record)
            assert main.saved.fusion["enabled"] is False
            restored = FusionRegistry.from_json(main.project, main.saved.fusion)
            assert restored.task_metrics == [record]
            assert main.active_team is None

    asyncio.run(scenario())
