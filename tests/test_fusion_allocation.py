# --------------------------------------------------------------------------
# Info      :   Frozen work-item allocations: N comes from the session preference, seats from the…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-22
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Frozen work-item allocations: N comes from the session preference, seats from the dispatch curve.

The route freezes items once; write delegations then must run on the frozen seat's model, inside
the frozen write scope, and every entry (structured, legacy, batch) refuses an item it never saw.
"""

from __future__ import annotations

import json
import os
import subprocess
from contextlib import asynccontextmanager
from dataclasses import replace

import pytest

from desktop.core.fusion import allocation
from core.fusion import identity
from desktop.core.fusion.tool_contract import ROUTE_DECLARATION, parse_route
from core.fusion.policy import FusionError, Policy
from desktop.core.fusion.registry import FusionRegistry
from core.tool.registry import validate_arguments
from desktop.setting.profile import AppSettings
from tests.chatgpt_support import make_engine
from tests.fake_responses import FakeResponses, call
from tests.test_fusion_identity_runtime import (
    LEGACY,
    LIGHT,
    MAIN,
    WORKER,
    _brief,
    _fusion,
    _gates,
    _identity_folder,
    _output,
    _turn,
)

pytestmark = pytest.mark.fusion_gates


# --------------------------------------------------------------------------- pure helpers


def _item(**overrides):
    return {
        "id": "w1",
        "workstream": "Inventory",
        "role": "worker",
        "score": 0.5,
        "reason": "Sits between the gates.",
        "paths": ["inventory.txt"],
        "deps": [],
        "acceptance": "Counts match.",
        **overrides,
    }


def _registry(tmp_path, preference=50):
    project = tmp_path / "project"
    project.mkdir(exist_ok=True)
    return FusionRegistry(project, Policy(MAIN, (WORKER,), LIGHT, 0, preference=preference))


def test_seal_derives_the_seat_from_the_session_preference():
    # N=50 is the declared midpoint: the low gate sits at 0.300, the high gate at 0.850.
    sealed = {
        score: allocation.seal(_item(score=score), 50)["seat"]
        for score in (0.29, "0.3", 0.5, 0.84, "0.85")
    }
    assert sealed[0.29] == "L3" and sealed["0.3"] == "L3", "at or under the low gate goes light"
    assert sealed[0.5] == "L2" and sealed[0.84] == "L2", "between the gates goes worker"
    assert sealed["0.85"] == "L1", "at or over the high gate goes main"
    assert all(allocation.seal(_item(score=score), 50)["N"] == 50 for score in sealed)


def test_seal_refuses_a_model_supplied_index_or_seat():
    with pytest.raises(ValueError, match="preference"):
        allocation.seal(_item(N=51), 50)
    with pytest.raises(ValueError, match="seat"):
        allocation.seal(_item(seat="L1"), 50)
    with pytest.raises(ValueError, match="Unknown work item fields"):
        allocation.seal(_item(model=WORKER), 50)
    with pytest.raises(ValueError, match="score"):
        allocation.seal(_item(score=1.5), 50)
    with pytest.raises(ValueError, match="integer"):
        allocation.seal(_item(), 50.0)
    record = allocation.seal(_item(), 50)
    assert allocation.seal(record, 50) == record, "a stored record re-seals unchanged"


def test_same_compares_supplied_fields_not_derived_ones():
    frozen = allocation.seal(_item(), 50)
    assert allocation.same(frozen, _item()) and allocation.same(frozen, frozen)
    assert not allocation.same(frozen, _item(score=0.9)), "a re-score is a different item"
    assert not allocation.same(frozen, _item(workstream="Renamed")) and not allocation.same(
        frozen, _item(reason="other")
    )


def test_deps_must_resolve_known_ids_without_cycles():
    first, second, third = _item(id="a"), _item(id="b", deps=["a"]), _item(id="c", deps=["a", "b"])
    assert allocation.check_deps([first, second, third]) == ""
    assert "unknown ids" in allocation.check_deps([second])
    assert "itself" in allocation.check_deps([_item(id="a", deps=["a"])])
    assert "cycle" in allocation.check_deps([_item(id="a", deps=["b"]), _item(id="b", deps=["a"])])


def test_covers_tightens_the_delegated_write_scope():
    record = _item(paths=["src"])
    assert allocation.covers(record, ("src/a.py", "src/lib/b.py"))
    assert not allocation.covers(record, ("src2/a.py",)) and not allocation.covers(
        record, ("other.txt",)
    )
    assert not allocation.covers(record, ()), (
        "declaring no paths reserves the project, not the frozen scope"
    )
    empty = _item(paths=[])
    assert not allocation.covers(empty, ("a.txt",)) and not allocation.covers(empty, ()), (
        "an empty frozen scope claims none"
    )


# --------------------------------------------------------------------------- protocol and registry


def _route(**overrides):
    return {
        "destination": "coder",
        "reason": "One coherent change.",
        "verification": "runner",
        **overrides,
    }


def test_parse_route_seals_items_under_the_runtime_N():
    route, problem = parse_route(_route(items=[_item()]), 50)
    assert problem == "" and route.items[0]["N"] == 50 and route.items[0]["seat"] == "L2"
    route, problem = parse_route(_route(items=[_item(N=51)]), 50)
    assert route is None and "preference" in problem, "the model cannot move the difficulty slider"
    route, problem = parse_route(_route(items=[_item()]))
    assert route is None and "N" in problem, "items need the runtime N even when none was passed"
    route, problem = parse_route(_route(items=[_item(new_facts="Evidence from the audit.")]), 50)
    assert problem == "" and route.items[0]["new_facts"] == "Evidence from the audit.", (
        "declared facts ride along"
    )
    route, problem = parse_route(_route(items=[_item(new_facts="")]), 50)
    assert route is None and "new_facts" in problem
    route, problem = parse_route(_route())
    assert route is not None and route.items == (), "item-less routes keep the old signature"


def test_route_guidance_uses_tool_fields_and_a_valid_item_example():
    parameters = ROUTE_DECLARATION["parameters"]
    items = parameters["properties"]["items"]
    description, example = items["description"].split("Example: ")
    identities = identity.load(None)
    roles = items["items"]["properties"]["role"]["enum"]
    assert roles == ["worker", "light"]
    for guidance in (identity.ALLOCATION, description):
        assert "score" in guidance and "n_i" not in guidance
        for role, names in ((roles[0], ("Coder", "QualitySampler")), (roles[1], ("Runner",))):
            assert all(identities.get(name).role == role for name in names)
            assert f"{role} ({', '.join(names)})" in guidance
    args = _route(items=[json.loads(example)])
    assert validate_arguments(parameters, args) == args
    route, problem = parse_route(args, 50)
    assert not problem and route.items[0]["score"] == "0.5"


@pytest.mark.parametrize("alias", ["n", "n_i", "difficulty"])
def test_route_rejects_score_alias_with_actionable_hint(alias):
    item = _item()
    item[alias] = item.pop("score")
    route, problem = parse_route(_route(items=[item]), 50)
    assert route is None and f"Unknown work item fields: {alias}." in problem
    assert "Use score" in problem


def test_route_reports_invalid_fields_and_items_together():
    first = _item(n_i=0.5, role="Coder")
    second = _item(id="second", workstream="Shipping", paths="src", reason="")
    route, problem = parse_route(_route(verification="full", items=[first, second]), 50)
    assert route is None
    route_problem, first_problem, second_problem = problem.splitlines()
    assert "verification depth" in route_problem
    assert (
        first_problem.startswith("Work item 1:")
        and "Unknown work item fields: n_i." in first_problem
    )
    assert (
        "Use score" in first_problem
        and "worker (Coder, QualitySampler) or light (Runner)" in first_problem
    )
    assert (
        second_problem.startswith("Work item 2:")
        and "reason" in second_problem
        and "paths" in second_problem
    )


def test_route_refuses_explicit_preference_even_when_it_matches():
    route, problem = parse_route(_route(items=[_item(N=50)]), 50)
    assert route is None and "Omit N" in problem and "session preference" in problem


@pytest.mark.parametrize("verification", ["self-check", "runner-and-sampler"])
def test_route_accepts_hyphenated_verification(verification):
    route, problem = parse_route(_route(verification=verification), 50)
    assert not problem and route.verification == verification.replace("-", "_")


def test_freeze_keeps_a_workstream_binding_stable(tmp_path):
    registry = _registry(tmp_path)
    assert registry.freeze([_item()], 50) == 1
    record = registry.allocation_for("Inventory", "worker")
    assert record["seat"] == "L2" and record["paths"] == ("inventory.txt",)
    assert registry.freeze([_item()], 50) == 1, "an identical re-freeze is a no-op"
    with pytest.raises(FusionError, match="already frozen"):
        registry.freeze([_item(score=0.9)], 50)
    with pytest.raises(FusionError, match="already frozen"):
        registry.freeze([_item(id="w2")], 50)
    with pytest.raises(FusionError, match="another workstream") as refusal:
        registry.freeze([_item(workstream="Second")], 50)
    assert "id 'w1'" in str(refusal.value)
    assert "workstream 'Inventory', role 'worker'" in str(refusal.value)
    assert "Reuse that frozen item unchanged" in str(refusal.value)
    assert list(registry.allocations.values()) == [record]


def test_freeze_keeps_the_record_when_the_preference_moves(tmp_path):
    registry = _registry(tmp_path)
    registry.freeze([_item()], 50)
    original = dict(registry.allocation_for("Inventory", "worker"))
    assert registry.freeze([_item()], 80) == 1, (
        "the identical item is a no-op under the new preference"
    )
    assert registry.allocation_for("Inventory", "worker") == original, (
        "the frozen record keeps its N and seat"
    )
    assert allocation.same(original, allocation.seal(_item(), 80)), (
        "N and seat never join the comparison"
    )
    with pytest.raises(FusionError, match="already frozen"):
        registry.freeze([_item(score=0.9)], 80)
    with pytest.raises(FusionError, match="new plan"):
        registry.freeze([_item(id="w2", new_facts="The audit renamed the ledger.")], 80)


def test_seal_keeps_declared_new_facts():
    record = allocation.seal(_item(new_facts=" The audit found PII. "), 50)
    assert record["new_facts"] == "The audit found PII."
    assert "new_facts" not in allocation.seal(_item(), 50)
    with pytest.raises(ValueError, match="new_facts"):
        allocation.seal(_item(new_facts="  "), 50)


def test_new_facts_reestimate_the_score_before_dispatch(tmp_path):
    registry = _registry(tmp_path)
    registry.freeze([_item()], 50)
    assert (
        registry.freeze(
            [
                _item(
                    score=0.9,
                    reason="Raised by the audit.",
                    new_facts="The audit found encrypted PII in the ledger.",
                )
            ],
            50,
        )
        == 1
    )
    record = registry.allocation_for("Inventory", "worker")
    assert (
        record["score"] == "0.9"
        and record["seat"] == "L1"
        and record["new_facts"] == "The audit found encrypted PII in the ledger."
    )
    assert registry.freeze([_item(score=0.9, reason="Raised by the audit.")], 50) == 1, (
        "the re-estimated item re-freezes identically"
    )


def test_new_facts_cannot_rewrite_identity_scope_or_dependencies(tmp_path):
    registry = _registry(tmp_path)
    registry.freeze([_item()], 50)
    for change in (
        {"id": "w2"},
        {"paths": ["other.txt"]},
        {"deps": ["x"]},
        {"acceptance": "Anything goes."},
    ):
        with pytest.raises(FusionError, match="new plan"):
            registry.freeze([_item(score=0.9, new_facts="Evidence.", **change)], 50)
    assert registry.allocation_for("Inventory", "worker")["score"] == "0.5", (
        "a refused re-estimate leaves the record alone"
    )


def test_new_facts_cannot_reestimate_an_owned_binding(tmp_path):
    registry = _registry(tmp_path)
    registry.freeze([_item()], 50)
    registry.assign_workstream("Inventory", ("inventory.txt",), WORKER, "worker", seat="L2")
    with pytest.raises(FusionError, match="new plan"):
        registry.freeze([_item(score=0.9, new_facts="Evidence.")], 50)


@pytest.fixture
def linked_module_registry(tmp_path):
    registry = _registry(tmp_path)
    actual, entry = registry.project / "actual", registry.project / "entry"
    actual.mkdir()
    try:
        if os.name == "nt":
            junction = subprocess.run(
                ["cmd", "/d", "/c", "mklink", "/J", "entry", "actual"],
                cwd=registry.project,
                capture_output=True,
            )
            if junction.returncode:
                pytest.skip(f"Directory junction creation failed (exit {junction.returncode}).")
        else:
            entry.symlink_to(actual, target_is_directory=True)
    except OSError as error:
        pytest.skip(f"Directory link creation is unavailable (errno {error.errno}).")
    try:
        assert entry.resolve() == actual.resolve()
        yield registry
    finally:
        entry.rmdir() if os.name == "nt" else entry.unlink()


@pytest.mark.parametrize("saved_binding", [True, False], ids=["exact-binding", "older-alias"])
def test_linked_module_owner_blocks_reestimate_and_checkpoint_reopens(
    linked_module_registry, saved_binding
):
    registry = linked_module_registry
    item = _item(workstream="entry", paths=["entry"])
    registry.freeze([item], 50)
    registry.freeze([{**item, "score": 0.6, "new_facts": "Found one more check."}], 50)
    expert = registry.assign("entry", WORKER, "worker", seat="L2")
    registry.begin(expert.id)
    registry.finish(expert.id, status="done", tokens=0)
    assert (expert.scope, expert.aliases, expert.allocation_workstream) == (
        "actual",
        ("entry",),
        "entry",
    )
    if not saved_binding:
        raw = registry.to_json()
        del raw["agents"][0]["allocationWorkstream"]
        registry = FusionRegistry.from_json(registry.project, raw)
    checkpoint = registry.to_json()

    with pytest.raises(FusionError, match="already has an owner"):
        registry.freeze([{**item, "score": 0.9, "new_facts": "Found a harder check."}], 50)
    assert registry.to_json() == checkpoint
    reopened = FusionRegistry.from_json(registry.project, json.loads(json.dumps(checkpoint)))
    assert reopened.to_json() == checkpoint
    assert (
        reopened.allocations[("entry", "worker")]["seat"] == reopened.agents[expert.id].seat == "L2"
    )


def test_restore_accepts_linked_binding_already_reestimated_by_an_older_version(
    linked_module_registry,
):
    registry = linked_module_registry
    item = _item(workstream="entry", paths=["entry"])
    registry.freeze([item], 50)
    expert = registry.assign("entry", WORKER, "worker", seat="L2")
    registry.begin(expert.id)
    registry.finish(expert.id, status="done", tokens=0)
    checkpoint = registry.to_json()
    # Emulate a checkpoint written before the re-estimate guard recognized the junction's owner.
    checkpoint["allocations"][0] = allocation.seal(
        {**item, "paths": ["actual"], "score": 0.9, "new_facts": "Found a harder check."}, 50
    )

    reopened = FusionRegistry.from_json(registry.project, json.loads(json.dumps(checkpoint)))
    assert reopened.to_json() == checkpoint
    assert (
        reopened.agents[expert.id].seat == "L2"
        and reopened.allocation_for("entry", "worker")["seat"] == "L1"
    )
    with pytest.raises(FusionError, match="seat is frozen"):
        reopened.assign("entry", MAIN, "worker", seat="L1")


def test_freeze_checks_dependencies_across_route_submissions(tmp_path):
    registry = _registry(tmp_path)
    registry.freeze([_item(id="a")], 50)
    assert registry.freeze([_item(id="b", workstream="Second", deps=["a"])], 50) == 1
    with pytest.raises(FusionError, match="unknown ids"):
        registry.freeze([_item(id="c", workstream="Third", deps=["missing"])], 50)
    with pytest.raises(FusionError, match="cycle"):
        registry.freeze(
            [
                _item(id="d", workstream="Fourth", deps=["e"]),
                _item(id="e", workstream="Fifth", deps=["d"]),
            ],
            50,
        )


def test_the_registry_roundtrip_restores_and_rejects_tampering(tmp_path):
    registry = _registry(tmp_path)
    registry.freeze([_item(), _item(id="w2", workstream="Second", score=0.9, deps=["w1"])], 50)
    registry.assign_workstream("Inventory", ("inventory.txt",), WORKER, "worker", seat="L2")
    restored = FusionRegistry.from_json(registry.project, registry.to_json())
    assert restored.allocations == registry.allocations
    (expert,) = restored.agents.values()
    assert expert.seat == "L2" and expert.model == WORKER
    for field, value in (("seat", "L1"), ("score", 0.9), ("N", "50.0")):
        raw = registry.to_json()
        raw["allocations"][0][field] = value
        with pytest.raises(FusionError, match="invalid"):
            FusionRegistry.from_json(registry.project, raw)
    raw = registry.to_json()
    raw["agents"][0]["seat"] = "L3"
    with pytest.raises(FusionError, match="invalid"):
        FusionRegistry.from_json(registry.project, raw)


def test_check_deps_walks_deep_chains_without_recursing():
    depth = 3000
    records = [
        allocation.seal(_item(id=f"w{i}", workstream=f"ws{i}", deps=[f"w{i - 1}"] if i else []), 50)
        for i in range(depth)
    ]
    assert allocation.check_deps(records) == ""
    records[0]["deps"] = (f"w{depth - 1}",)
    assert "cycle" in allocation.check_deps(records)


def test_freeze_refuses_to_grow_past_the_allocation_cap(tmp_path):
    registry = _registry(tmp_path)
    with pytest.raises(FusionError, match="1024"):
        registry.freeze([_item(id=f"w{i}", workstream=f"ws{i}") for i in range(1025)], 50)


def test_begin_waits_for_the_item_dependencies(tmp_path):
    registry = _registry(tmp_path)
    registry.freeze([_item(id="a"), _item(id="b", workstream="Second", deps=["a"])], 50)
    first = registry.assign_workstream("Inventory", ("inventory.txt",), WORKER, "worker", seat="L2")
    second = registry.assign_workstream("Second", ("second.txt",), WORKER, "worker", seat="L2")
    with pytest.raises(FusionError, match="unfinished dependencies: a"):
        registry.begin(second.id)
    registry.begin(first.id)
    with pytest.raises(
        FusionError, match="unfinished dependencies"
    ):  # a running dependency is not done
        registry.begin(second.id)
    registry.finish(first.id, status="done", tokens=0)
    registry.begin(second.id)
    assert second.status == "running"


# --------------------------------------------------------------------------- runtime


async def _declared_turn(main, fake, *responses):
    """V3's intent gate refuses undeclared routes and delegations, so the fake script declares a simple execution first."""
    return await _turn(
        main,
        fake,
        call(
            "declare_topic",
            {"kind": "simple", "intent": "execute", "topic": "Run the scripted allocation."},
            call_id="declare",
        ),
        *responses,
    )


@asynccontextmanager
async def _seats(tmp_path, *, active=("route", "brief", "v3"), preference=50, reasoning=None):
    """The identity fixture with a controllable preference and per-seat reasoning."""
    project = tmp_path / "project"
    project.mkdir()
    _identity_folder()
    with FakeResponses() as fake:
        engine = make_engine(tmp_path, fake, settings=AppSettings(fusion_gates=_gates(*active)))
        main = await engine.open_new(project, model="gpt-6.1-sol", autonomy="full")
        main.enable_fusion(
            Policy(
                MAIN,
                (WORKER,),
                LIGHT,
                0,
                max_seconds=30,
                preference=preference,
                reasoning=reasoning or {},
            )
        )
        try:
            yield main, fake
        finally:
            await engine.close_all()


@pytest.mark.parametrize(
    "stored_alias, original_scope, alternate_scope",
    [
        (False, "src/sub", r"src\sub"),
        (True, "src/sub", r"src\sub"),
        (True, r"src\sub", "src/sub"),
    ],
    ids=["new-freeze", "older-checkpoint", "older-checkpoint-backslash-first"],
)
def test_slash_alias_does_not_block_resuming_the_original_frozen_scope(
    tmp_path, stored_alias, original_scope, alternate_scope
):
    registry = _registry(tmp_path)
    item = _item(id="original", workstream=original_scope, score=0.85, paths=[original_scope])
    alias = {**item, "workstream": alternate_scope, "paths": [alternate_scope]}
    competing = {**alias, "id": "competing", "score": 0.5}
    registry.freeze([item], 50)
    original = registry.assign(original_scope, MAIN, "worker", seat="L1")
    registry.begin(original.id)
    registry.finish(original.id, status="interrupted", tokens=0)
    original.status, original.replaced_status = "retired", "interrupted"
    registry.policy = replace(registry.policy, main=LIGHT, preference=100)
    frozen = dict(registry.allocation_for(original_scope, "worker"))

    if stored_alias:
        # Old checkpoints could contain both raw keys; the competing item's dependency must not block the original.
        raw = registry.to_json()
        raw["allocations"].extend(
            [
                allocation.seal(_item(id="waiting", workstream="Unfinished"), 50),
                allocation.seal({**competing, "deps": ["waiting"]}, 50),
            ]
        )
        registry = FusionRegistry.from_json(registry.project, raw)
        assert registry.allocation_for(alternate_scope, "worker")["id"] == "competing"
        with pytest.raises(FusionError, match="frozen"):
            registry.assign(alternate_scope, WORKER, "worker", seat="L2", resume=True)
    else:
        with pytest.raises(FusionError, match="already frozen"):
            registry.freeze([competing], 50)
        # An otherwise identical spelling is still a no-op even when the current N would pick a different seat.
        assert registry.freeze([alias], 0) == 1
        assert list(registry.allocations.values()) == [frozen]
        assert registry.allocation_for(alias["workstream"], "worker") == frozen

    scope = original_scope if stored_alias else alternate_scope
    successor = registry.assign(scope, LIGHT, "worker", seat="L1", resume=True)
    assert (successor.scope, successor.seat, successor.transferred_from) == (
        "src/sub",
        "L1",
        original.id,
    )
    registry.begin(successor.id, resume=True)
    assert registry.calls == 2 and registry.allocation_for(original_scope, "worker") == frozen


def _legacy_same_seat_checkpoint(registry, *, deps=(), second_scope="src/sub"):
    raw = registry.to_json()
    first_scope = r"src\sub" if second_scope == "src/sub" else "src/sub"
    raw["allocations"] = [
        allocation.seal(
            _item(id="first", workstream=first_scope, score=0.85, paths=["src/sub"]), 50
        ),
        allocation.seal(
            _item(id="second", workstream=second_scope, score=0.9, paths=["src/sub"], deps=deps), 50
        ),
        allocation.seal(_item(id="before", workstream="before", paths=["before"]), 50),
    ]
    return FusionRegistry.from_json(registry.project, raw)


def test_retired_legacy_scope_resumes_the_exact_same_seat_key(tmp_path):
    registry = _legacy_same_seat_checkpoint(_registry(tmp_path))
    original = registry.assign("src/sub", MAIN, "worker", seat="L1")
    registry.begin(original.id)
    registry.finish(original.id, status="interrupted", tokens=0)
    original.status, original.replaced_status = "retired", "interrupted"
    registry.policy = replace(registry.policy, main=LIGHT)
    raw = registry.to_json()
    raw["agents"][0].pop(
        "allocationWorkstream", None
    )  # The old checkpoint did not retain the raw binding.
    registry = FusionRegistry.from_json(registry.project, raw)

    assert registry.allocation_for("src/sub", "worker")["id"] == "second"
    successor = registry.assign("src/sub", LIGHT, "worker", resume=True, seat="L1")
    assert successor.transferred_from == original.id and successor.status == "interrupted"
    registry.begin(successor.id, resume=True)
    registry.finish(successor.id, status="done", tokens=0)
    registry = FusionRegistry.from_json(registry.project, registry.to_json())
    with pytest.raises(FusionError, match="frozen"):
        registry.assign(r"src\sub", LIGHT, "worker", resume=True, seat="L1")
    assert registry.assign("src/sub", LIGHT, "worker", resume=True, seat="L1").id == successor.id


@pytest.mark.parametrize("scope", ["src/sub", r"src\sub"], ids=["slash", "backslash"])
def test_legacy_scope_checks_dependencies_of_the_exact_same_seat_key(tmp_path, scope):
    registry = _legacy_same_seat_checkpoint(
        _registry(tmp_path), deps=["before"], second_scope=scope
    )
    record = registry.allocation_for(scope, "worker")
    assert record["id"] == "second" and record["seat"] == "L1"
    expert = registry.assign(
        scope, registry.policy.seat_model(record["seat"]), "worker", seat=record["seat"]
    )
    registry = FusionRegistry.from_json(registry.project, registry.to_json())
    with pytest.raises(FusionError, match="unfinished dependencies: before"):
        registry.begin(expert.id)
    assert registry.calls == 0

    before = registry.assign("before", WORKER, "worker", seat="L2")
    registry.begin(before.id)
    registry.finish(before.id, status="done", tokens=0)
    registry.begin(expert.id)
    assert registry.calls == 2
