# --------------------------------------------------------------------------
# Info      :   Exercise editable identity tools and All through the catalog and real worker loop.
# Author    :   WittyCode contributors
# Date      :   2026-12-11
# Guide     :   Run with the managed runner; all profiles and providers are test-owned.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------

import asyncio
from types import SimpleNamespace

import pytest

from core.fusion.catalog.expert_catalog import ExpertCatalog, WORK_TYPES
from core.fusion.catalog.identity import load
from core.harness.command_call import ALLOW
from core.harness.toolset import mcp_name
from tests.fake_responses import call, say
from tests.fakes import until
from tests.fusion.test_permission_passthrough import _task
from tests.test_fusion_identity_runtime import _fusion, _output
from tests.test_harness_toolset import StubClient, call as tool_call, make, tool


@pytest.mark.parametrize("work_type", WORK_TYPES)
def test_all_is_independent_of_the_work_type_and_survives_catalog_reopen(tmp_path, work_type):
    catalog = ExpertCatalog(tmp_path / "catalog")
    made = catalog.create(
        stable_id="fixture",
        name="Fixture",
        work_type=work_type,
        markdown="---\ntools: all\n---\nCarry out the requested work.",
    )
    reopened = ExpertCatalog(tmp_path / "catalog").resolve(made.stable_id)
    assert reopened.identity.tools == {"all"}
    assert reopened.instructions == "Carry out the requested work."
    assert "tools: all" in reopened.markdown


@pytest.mark.parametrize("name", ["Coder", "Runner", "QualitySampler", "Observer"])
def test_builtin_tools_are_versioned_and_can_be_changed_to_all(tmp_path, name):
    catalog = ExpertCatalog(tmp_path / "catalog")
    original = catalog.resolve(name)
    changed = catalog.update(name, markdown="---\ntools: all\n---\nUse the requested tools.")
    reopened = ExpertCatalog(tmp_path / "catalog")
    assert reopened.resolve(name).identity.tools == {"all"}
    assert reopened.resolve_version(name, 0) == original
    assert reopened.resolve_version(name, changed.version).identity.tools == {"all"}
    reopened.update(name, name="Fixture identity")
    assert reopened.resolve(name).identity.tools == {"all"}


def test_legacy_markdown_and_existing_work_type_changes_keep_user_selected_tools(tmp_path):
    (tmp_path / "runner.md").write_text(
        "---\nname: Runner\ntools: read, edit, exec\n---\nUse these tools.", encoding="utf-8"
    )
    assert load(tmp_path).get("Runner").tools == {"read", "edit", "exec"}
    catalog = ExpertCatalog(tmp_path / "catalog")
    catalog.create(
        stable_id="fixture", name="Fixture", work_type="execute", markdown="---\n---\nWork."
    )
    catalog.update("fixture", work_type="observe")
    resolved = catalog.resolve("fixture")
    assert resolved.identity.tools == {"read", "edit", "exec"}
    assert "tools:" in resolved.markdown


def test_all_exposes_the_full_session_manifest_and_runs_external_and_memory_writes(tmp_path):
    async def run():
        external = StubClient("fixture", [tool("fixture", "write", readOnlyHint=False)])
        memory = StubClient("wittycode-memory", [tool("wittycode-memory", "memory_write")])
        tools = make(tmp_path, "full", [external, memory])
        tools.asker = lambda *_: None
        tools.plan_submitter = lambda *_: None
        tools.context.history_recall = SimpleNamespace(declared=True, enabled=True)
        manifest = tools.declarations()
        tools.identity_tools = frozenset({"all"})
        assert tools.declarations() == manifest
        assert {"ask_user", "recall_history", "submit_plan"} <= {d["name"] for d in manifest}
        for client, name in ((external, "write"), (memory, "memory_write")):
            action = tool_call(mcp_name(client.name, name))
            assert tools.check(action).verdict == ALLOW
            assert not (await tools.run(action)).is_error
            assert client.calls == [(name, {})]

    asyncio.run(run())


@pytest.mark.parametrize("kind,readonly", [("read", True), ("edit", False)])
def test_non_all_maps_mcp_tools_to_their_configured_category(tmp_path, kind, readonly):
    client = StubClient("fixture", [tool("fixture", "action", readOnlyHint=readonly)])
    tools = make(tmp_path, "full", [client])
    tools.identity_tools = frozenset({kind})
    action = tool_call(mcp_name("fixture", "action"))
    assert tools.known(action.name) and tools.check(action).verdict == ALLOW


def test_a_new_all_worker_can_ask_main_write_and_use_its_own_recall_contract(tmp_path):
    async def run():
        async with _fusion(tmp_path, active=("v3",)) as (main, fake):
            catalog = main.manager.professors.open()
            catalog.update(
                "Coder", markdown="---\ntools: all\n---\nComplete the requested fixture."
            )
            assert (await main.active_team.experts.current_profile("Coder")).tools == {"all"}
            api, task = await _task(main)
            fake.script(
                call(
                    "ask_user",
                    {"questions": [{"question": "Which fixture?", "options": ["Keep", "Change"]}]},
                    call_id="question",
                ),
                call(
                    "create_file",
                    {"file_path": "scope/delivery.txt", "content": "kept"},
                    call_id="write",
                ),
                say("The selected fixture was delivered."),
            )
            assert await api.task_push(task) == 0
            await until(lambda: main.agent_prompts())
            (agent,) = main.agents
            prompt = main.agent_prompts()[0]
            assert main.answer_agent_question(agent, prompt.id, ["Keep"])
            assert (await api.next_notice())["status"] == "completed"
            child = main.agents[agent].controller
            assert "Keep" in _output(child, "question")
            assert (main.project / "scope/delivery.txt").read_text() == "kept"
            recall = child._context.history_recall
            assert (
                recall.enabled
                and recall.controller is child
                and recall.mirror is child.archive_mirror
            )
            assert "recall_history" in {d["name"] for d in child._tools.declarations()}

    asyncio.run(run())
