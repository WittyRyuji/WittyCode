# --------------------------------------------------------------------------
# Info      :   Validate detached team configuration and usage without restoring an engine.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Only counters from retained experts seed a new execution binding.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import pytest

from core.fusion.continuity import RetainedTeam, snapshot
from core.fusion.policy import FusionError, Policy
from core.fusion.registry import FusionRegistry
from core.session.token_count import Tokens
from core.session.token_count import UsageLedger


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
        with pytest.raises(FusionError):
            RetainedTeam.decode(tmp_path, {**raw, **bad})
    assert registry.calls == 0 and registry.agents[expert.id] is expert
