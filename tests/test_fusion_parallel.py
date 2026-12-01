"""Functional expert affinity and actual overlapping model execution, using only local fakes."""
from __future__ import annotations

import asyncio
import json

import pytest

from desktop.core.fusion.registry import FusionError, FusionRegistry, Policy
from tests.chatgpt_support import finish_turn
from tests.fake_responses import call, calls, say
from tests.fakes import until

MAIN, WORKER = "chatgpt:gpt-6.1-sol", "chatgpt:gpt-6-luna"


def task(name, paths):
    return {"workstream": name, "paths": paths, "model": WORKER, "role": "worker", "task": "Implement this deliverable and report evidence."}


def test_workstream_spans_files_reuses_context_and_round_trips(tmp_path):
    registry = FusionRegistry(tmp_path, Policy(MAIN, (WORKER,), WORKER, 0))
    first = registry.assign_workstream("Login flow", ("frontend/login.ts", "desktop/auth.py"), WORKER, "worker")
    registry.begin(first.id)
    registry.finish(first.id, status="done", tokens=25)
    assert registry.assign_workstream("login FLOW", ("tests/auth.py", "docs/login.md"), WORKER, "worker") is first
    other = registry.assign_workstream("Documentation", ("docs/login.md",), WORKER, "worker")
    assert other.id != first.id, "a file may participate in different responsibilities, not permanently own an expert"
    restored = FusionRegistry.from_json(tmp_path, json.loads(json.dumps(registry.to_json())))
    assert restored.agents[first.id].workstream == "Login flow"
    assert restored.assign_workstream("Login flow", ("frontend/session.ts",), WORKER, "worker").id == first.id
    assert restored.tokens == 25


def test_concurrent_writers_conflicts_and_restored_incomplete_work(tmp_path):
    registry = FusionRegistry(tmp_path, Policy(MAIN, (WORKER,), WORKER, 0))
    a = registry.assign_workstream("Login", ("frontend/auth", "desktop/auth.py"), WORKER, "worker")
    b = registry.assign_workstream("Icons", ("frontend/icons",), WORKER, "worker")
    conflict = registry.assign_workstream("Auth tests", ("frontend/auth/test.ts",), WORKER, "worker")
    unknown = registry.assign_workstream("Unscoped review", (), WORKER, "worker")
    registry.begin(a.id)
    registry.begin(b.id)
    with pytest.raises(FusionError, match="already running"):
        registry.begin(a.id)
    for agent in (conflict, unknown):
        with pytest.raises(FusionError, match="overlapping"):
            registry.begin(agent.id)
    assert registry.calls == 2
    restored = FusionRegistry.from_json(tmp_path, registry.to_json())
    assert restored.agents[a.id].status == restored.agents[b.id].status == "interrupted"
    with pytest.raises(FusionError, match="incomplete"):
        restored.begin(a.id)
    registry.finish(a.id, status="done", tokens=10)
    registry.begin(conflict.id)
    assert b.status == conflict.status == "running"


@pytest.mark.parametrize("batch", [False, True])
@pytest.mark.parametrize("stop", [False, True])
def test_independent_workers_overlap_and_stop_without_replay(tmp_path, batch, stop):
    async def go():
        from tests.test_fusion_debate_runtime import _declare
        from tests.test_fusion_identity_runtime import _fusion, _turn
        from tests.test_fusion_route_runtime import UNIT_GATES, _report, _unit

        async with _fusion(tmp_path, active=UNIT_GATES) as (main, fake):
            names = ('login', 'icons')
            units = [_unit(name, paths=[f'{name}.txt'], review_required=False) for name in names]
            main.mode = 'spec'
            await _turn(main, fake, _declare('simple', 'plan'), call('submit_work_plan', {'data': {'units': units}}),
                        call('submit_plan', {'plan': 'Implement both independent deliverables.'}))
            runtime = main._fusion
            plan, = runtime.registry.plans.values()
            actions = [{'unit': name} for name in names]
            dispatch = call('delegate_tasks', {'tasks': actions}) if batch else calls([
                ('delegate_task', json.dumps(item), f'call-{i}', f'fc-{i}') for i, item in enumerate(actions)])
            before = len(fake.requests)
            inspect = call('list_dir', {'directory_path': '.'})
            fake.script(dispatch, [('hold', 'first'), *inspect], [('hold', 'second'), *inspect])
            try:
                assert main.approve_plan(main.saved.plan['id'])
                await until(lambda: len(fake.requests) >= before + 3 or not main.busy, timeout=10)
                assert len(fake.requests) == before + 3 and len(runtime._active) == 2
                assert {view.record.workstream for view in main.agents.values()} == set(names)
                assert all(view.record.status == 'running' for view in main.agents.values())
                assert runtime.registry.calls == 2
                if stop:
                    await main.interrupt()
                    await finish_turn(main)
                    assert not runtime._active and not runtime._delegations
                    assert all(view.record.status == 'interrupted' for view in main.agents.values())
                    saved = main.manager.sessions.load(main.session_id)
                    assert all(record['status'] == 'interrupted' for record in saved.fusion['agents'])
                    assert len(fake.requests) == before + 3 and not any((main.project / f'{n}.txt').exists() for n in names)
                else:
                    # Either writer may reach the transport first. Release one at a time and use its actual frozen scope.
                    for i, hold in enumerate(('first', 'second')):
                        packet = fake.requests[before + i + 1]['input'][-1]['content'][0]['text']
                        name, = [n for n in names if f'{n}.txt' in packet]
                        fake.script(call('create_file', {'file_path': f'{name}.txt', 'content': name}, call_id=f'write-{name}'),
                                    _report(evidence=[f'{name} delivered']), _report(evidence=[f'{name} checked']))
                        if i:
                            fake.script(say('Both reports verified.'))
                        fake.release(hold)
                        await until(lambda: plan['cases'][name]['next'] == 'done' or not main.busy)
                        assert plan['cases'][name]['next'] == 'done' and (main.project / f'{name}.txt').read_text() == name
                        assert runtime.registry.tokens == (i + 1) * 600  # Four fake responses per unit, counted once.
                    await finish_turn(main)
                    assert not runtime._active and len(fake.requests) == before + 10
                    assert main.saved.turns[-1].fusion_outcome == 'verified'
                    bindings = {k: v.record.session_id for k, v in main.agents.items()}
                    engine, project, ident = main.manager, main.project, main.session_id
                    await engine.close(main)
                    resumed = await engine.open_saved(project, ident)
                    assert {k: v.record.session_id for k, v in resumed.agents.items()} == bindings
                    assert resumed._fusion.registry.tokens == runtime.registry.tokens and len(fake.requests) == before + 10
            finally:
                fake.release('first')
                fake.release('second')
    asyncio.run(go())


def test_failed_reservation_checkpoint_does_not_leave_phantom_running_experts(tmp_path, monkeypatch):
    from tests.test_fusion_debate_runtime import _declare
    from tests.test_fusion_identity_runtime import _fusion, _output, _turn
    from tests.test_fusion_route_runtime import UNIT_GATES

    async def go():
        async with _fusion(tmp_path, active=UNIT_GATES) as (main, fake):
            rt = main._fusion
            save = main._save_now
            refused = []

            def denied(**kwargs):
                if not refused and any(case.get('reserved_expert') for plan in rt.registry.plans.values()
                                      for case in plan['cases'].values()):
                    refused.append(True)
                    raise OSError('test checkpoint failure')
                return save(**kwargs)

            monkeypatch.setattr(main, '_save_now', denied)
            await _turn(main, fake, _declare(), call('delegate_task', {'task': 'Inspect login.', 'paths': [],
                        'acceptance': 'Report findings.'}, call_id='delegate'), say('No expert started.'), say('Stopped.'))
            assert refused == [True] and 'test checkpoint failure' in _output(main, 'delegate')
            plan, = rt.registry.plans.values()
            case = plan['cases']['task']
            assert case['next'] == 'worker' and case['revision'] == 0 and not case['attempts']
            assert not {'reserved_expert', 'reserved', 'journal'} & case.keys()
            assert rt.registry.calls == 0 and not rt.registry.agents and not main.agents
            saved = main.manager.sessions.load(main.session_id)
            assert saved.fusion['calls'] == 0 and not saved.fusion['agents']
            assert not any('@@FPACK' in str(request['input']) for request in fake.requests)
    asyncio.run(go())


def test_legacy_module_archive_and_transferred_owner_can_adopt_a_workstream(tmp_path):
    registry = FusionRegistry(tmp_path, Policy(MAIN, (MAIN, WORKER), WORKER, 0))
    old = registry.assign("src/auth", WORKER, "worker")
    archive = registry.to_json()
    archive["version"] = 1
    for entry in archive["agents"]:
        entry.pop("workstream")
        entry.pop("paths")
    restored = FusionRegistry.from_json(tmp_path, archive)
    replacement = restored.transfer(old.id, MAIN, "worker")
    assert restored.assign_workstream("src/auth", ("frontend/auth", "desktop/auth.py"), MAIN, "worker") is replacement
    final = FusionRegistry.from_json(tmp_path, restored.to_json())
    assert final.agents[replacement.id].transferred_from == old.id
    assert final.agents[replacement.id].paths == ("frontend/auth", "desktop/auth.py")


@pytest.mark.fusion_gates
def test_acp_main_uses_the_guarded_batch_bridge_for_parallel_workers(tmp_path):
    from tests.app_support import ready_core
    from tests.fusion_acp_support import make_guarded_engine
    from tests.test_fusion_route_runtime import _report, _unit

    async def go():
        harness = make_guarded_engine(tmp_path)
        core, fake, _, _, _ = await ready_core(tmp_path, devin_engine=harness.engine)
        try:
            await until(lambda: any(item["source"] == "devin" for item in core.catalog.models), timeout=20)
            cid = (await core.call('session.new', {'projectId': str(tmp_path / 'proj'), 'settings': {'autonomy': 'full'}}))['id']
            main = core._by_cid[cid].controller
            main.enable_fusion(Policy('devin:swe-2-high', (WORKER,), WORKER, 0))
            main.mode = 'spec'
            names = ('login', 'icons')
            units = [_unit(name, paths=[f'{name}.txt'], review_required=False) for name in names]
            assert main.send_prompt('[fusion-batch-plan] ' + json.dumps(units))
            await finish_turn(main, timeout=30)
            rt = main._fusion
            plan, = rt.registry.plans.values()
            assert not plan['activated'] and main.saved.plan['status'] == 'pending'
            inspect = call('list_dir', {'directory_path': '.'}, call_id='inspect')
            fake.script([('hold', 'one'), *inspect], [('hold', 'two'), *inspect])
            assert main.approve_plan(main.saved.plan['id'])
            await until(lambda: len(fake.requests) == 2 or not main.busy, timeout=30)
            assert len(fake.requests) == 2 and len(rt._active) == 2
            assert all(view.record.status == 'running' for view in main.agents.values())
            for request, hold in zip(fake.requests[:2], ('one', 'two')):
                packet = request['input'][-1]['content'][0]['text']
                name, = [n for n in names if f'{n}.txt' in packet]
                fake.script(call('create_file', {'file_path': f'{name}.txt', 'content': name}, call_id=f'write-{name}'),
                            _report(evidence=[f'{name} delivered.']), _report(evidence=[f'{name} checked.']))
                fake.release(hold)
                await until(lambda: plan['cases'][name]['next'] == 'done' or not main.busy)
                assert plan['cases'][name]['next'] == 'done'
                assert (main.project / f'{name}.txt').read_text() == name
            await finish_turn(main, timeout=30)
            assert len(main.agents) == 4 and all(view.record.status == 'done' for view in main.agents.values())
            assert sum(item.get('name') == 'delegate_tasks' for item in main.saved.items) == 1
            assert rt.registry.tokens == 1200 and main.saved.turns[-1].fusion_outcome == 'verified'
        finally:
            fake.release("one")
            fake.release("two")
            await core.shutdown()
    asyncio.run(go())
