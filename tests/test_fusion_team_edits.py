# --------------------------------------------------------------------------
# Info      :   Verify team edit receipts independently of a desktop or executing agent.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   An archive read is not an acknowledgement, a transfer or a new work order.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import asyncio
from unittest.mock import AsyncMock, Mock

import pytest

from core.fusion.team.policy import FusionError, Policy
from core.fusion.team.registry import FusionRegistry
from core.fusion.team.team_edits import TeamEdits

MAIN, WORKER = "chatgpt:main", "chatgpt:worker"


@pytest.mark.parametrize("operation", ["transfer", "resume", "authorize", "budget"])
@pytest.mark.parametrize("failure", [None, "stale", "write"])
def test_only_current_durable_team_changes_publish(tmp_path, operation, failure):
    registry = FusionRegistry(tmp_path, Policy(MAIN, (MAIN, WORKER), WORKER, 0))
    expert = registry.assign("src/reports", WORKER, "worker")
    expert.status, registry.unmetered = "interrupted", True
    original = registry.to_json()
    current = True
    save = Mock(side_effect=OSError("checkpoint refused") if failure == "write" else None)
    added, changed = Mock(), Mock()

    async def read(ident):
        nonlocal current
        assert ident == expert.id and registry.to_json() == original
        current = failure != "stale"

    archive = AsyncMock(side_effect=read)
    edits = TeamEdits(
        registry,
        current=lambda: current,
        available=lambda _: True,
        load_archive=archive,
        known_tokens=lambda: 500,
        checkpoint=save,
        changed=changed,
        added=added,
    )

    async def invoke():
        nonlocal current
        if operation == "transfer":
            return await edits.transfer(expert.id, MAIN, "worker")
        if operation == "resume":
            return await edits.resume_expert(expert.id)
        current = failure != "stale"
        if operation == "authorize":
            return edits.authorize_worker("devin:worker")
        for tokens, unknown in ((499, True), (501, False), (501, "yes")):
            with pytest.raises(FusionError):
                edits.update_budget(5, tokens, accept_unknown=unknown)
            assert registry.to_json() == original
        return edits.update_budget(5, 501, accept_unknown=True)

    if failure == "write":
        with pytest.raises(OSError, match="checkpoint refused"):
            asyncio.run(invoke())
    elif failure == "stale" and operation != "resume":
        with pytest.raises(FusionError):
            asyncio.run(invoke())
    else:
        result = asyncio.run(invoke())
        if failure == "stale":
            assert result is False
        elif operation == "transfer":
            assert (
                registry.agents[result].transferred_from == expert.id and expert.status == "retired"
            )
        elif operation == "resume":
            assert result and expert.status == "idle"
        elif operation == "authorize":
            assert result and "devin:worker" in registry.policy.workers
        else:
            assert registry.policy.max_tokens == 501 and not registry.unmetered
    assert archive.await_count == int(operation in ("resume", "transfer"))
    assert save.call_count == int(failure != "stale")
    assert changed.call_count == int(failure is None)
    assert added.call_count == int(failure is None and operation == "transfer")
    assert registry.calls == 0
    if failure:
        assert registry.to_json() == original
