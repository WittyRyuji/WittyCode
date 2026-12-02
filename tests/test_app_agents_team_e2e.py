"""The right-hand Agents Team keeps each Sub-Agent's records and prompts usable."""
from __future__ import annotations

import pytest

from tests.electron_support import open_rig, run
from tests.fake_responses import call, say, usage
from tests.fakes import until
from tests.test_app_fusion_e2e import select_fusion
from tests.test_fusion_debate_runtime import _declare
from tests.test_fusion_route_runtime import UNIT_GATES, _unit
from tests.ui_support import wait_for

pytestmark = [pytest.mark.ui, pytest.mark.fusion_gates(*UNIT_GATES)]


def report(text):
    return call('submit_report', {'status': 'done', 'summary': text, 'evidence': [text]}, text=text, call_id='report')


@pytest.mark.parametrize("size,with_plan", [((1440, 900), True), ((1100, 600), False)])
def test_team_rail_and_agent_prompts_do_not_depend_on_a_plan(tmp_path, size, with_plan):
    async def scenario():
        rig = await open_rig(tmp_path, size=size)
        try:
            for key, value in {"fusionMain": "chatgpt:gpt-6.1-sol", "fusionWorkers": ["chatgpt:gpt-6-luna"], "fusionLight": "chatgpt:gpt-6-luna"}.items():
                await rig.core.call("settings.set", {"key": key, "value": value})
            await select_fusion(rig)
            await rig.click(".chip-model")
            await rig.wait_text(".menu-head", "WittyCode")
            await rig.capture(tmp_path / f"fusion-menu-{size[0]}.png")
            await rig.press("Escape")
            await rig.click(".chip-permission")
            await rig.click_text(".menu-item", "询问")
            rig.plan.script(_declare('simple', 'execute'))
            if with_plan:
                rig.plan.script(call("todo_write", {"todos": [{"content": "检查模块", "status": "in_progress"}, {"content": "验证结果", "status": "pending"}]}))
            brief = 'Inspect the frontend. ' + ' '.join(
                f"Sample {i + 1}: " + "Compare the example data to the expected results and record the differences. " * 10
                for i in range(2)
            )
            rig.plan.script(
                call('delegate_task', {'paths': [], 'task': brief, 'acceptance': 'Record and verify differences.'}),
                call('list_dir', {'directory_path': '.'}, text='Inspecting samples.', used=usage(260, 35, 50)),
                [('hold', 'coder'), *report('Frontend report.')],
                call('list_dir', {'directory_path': '.'}, text='Checking the regression.'),
                [('hold', 'runner'), *report('Tests report.')],
                say("Team reports checked."),
            )
            await rig.send("Inspect the two modules")
            await rig.wait_text('.conversation-rail .agent-chip', 'Coder-task')
            assert await rig.text(".agentbar-title") == "Agents Team"
            assert not await rig.exists(".conversation-column .agentbar"), "the team no longer occupies the composer column"
            assert await rig.exists(".planpanel") == with_plan
            if with_plan:
                assert await rig.js("document.querySelector('.agentbar').getBoundingClientRect().top > document.querySelector('.planpanel').getBoundingClientRect().bottom"), "the team is below the plan with a separate divider"
                await rig.click(".plan-close")
                assert await rig.exists(".conversation-rail .agentbar"), "dismissing the plan does not dismiss Agents"
                await rig.click(".plan-toggle:not(.agents-toggle)")
            else:
                await rig.click(".agents-toggle")
                await rig.wait_for(".conversation-rail", 0)
                await rig.click(".agents-toggle")
                await rig.wait_for(".conversation-rail .agentbar")
            assert await rig.js("document.documentElement.scrollWidth <= innerWidth")
            assert not await rig.exists(".agent-flow .react-flow__node-nest")
            assert await rig.text(".agent-flow button .agent-flow-model") == 'Coder'
            await rig.capture(tmp_path / f"agents-team-{size[0]}.png")
            await rig.click(".agent-chip")
            await rig.wait_text('.agentpanel-run', 'Inspecting samples.')
            await rig.wait_text('.agentpanel-tokens', '合计 295 Token')
            await rig.wait_text(".agentpanel .agent-chip.on .agent-chip-tokens", "295 Token")
            await rig.wait_text(".agentpanel .agentbar-tokens", "295 Token")
            assert await rig.js("""(() => {
                const panel = document.querySelector('.agentpanel');
                const team = panel.querySelector('.agentbar');
                const head = team.querySelector('.agentbar-head'), chip = team.querySelector('.agent-chip');
                const task = panel.querySelector('.agentpanel-task-text'), run = panel.querySelector('.agentpanel-run');
                return panel.scrollHeight <= panel.clientHeight + 1 && panel.clientWidth >= 400 &&
                    team.clientHeight >= head.offsetHeight + chip.offsetHeight && run.clientHeight >= 160 &&
                    task.textContent.length >= 1400 && task.scrollHeight > task.clientHeight;
            })()"""), "a long brief leaves both inspector panes usable"
            await rig.click(".agentpanel-task-toggle")
            assert await rig.js("""(() => {
                const panel = document.querySelector('.agentpanel');
                const task = panel.querySelector('.agentpanel-task-text.expanded');
                return task && task.scrollHeight > task.clientHeight && panel.scrollHeight <= panel.clientHeight + 1 &&
                    panel.querySelector('.agentpanel-run').clientHeight > 0;
            })()""")
            await rig.click(".agentpanel-task-toggle")
            rig.plan.release('coder')
            await rig.wait_text('.agentpanel .agent-chip', 'Runner-task')
            assert await rig.js("document.querySelector('.agentpanel .agent-history-toggle').getAttribute('aria-expanded') === 'false'")
            assert await rig.texts(".agentpanel .agent-name") == ["Runner-task"]
            await rig.click(".agentpanel .agent-history-toggle")
            await rig.wait_for(".agentpanel .agent-chip", 2)
            assert await rig.texts(".agentpanel .agent-name") == ["Runner-task", "Coder-task"]
            assert await rig.js("document.querySelector('.agentpanel .agent-list').getBoundingClientRect().bottom <= document.querySelector('.agentpanel .agent-history').getBoundingClientRect().top")
            await rig.click(".agentpanel .agent-chip", 0)
            await rig.wait_text('.agentpanel-run', 'Checking the regression.')
            assert await rig.js("document.querySelector('.agentpanel .agent-chip.on .agent-name').textContent === 'Runner-task'")
            assert await rig.js("document.querySelector('.conversation-column').getBoundingClientRect().width >= 400"), "the narrow inspector overlays rather than crushes the composer"
            rig.plan.release('runner')
            await rig.wait_text(".agentpanel-run", "Tests report.")
            await until(lambda: rig.core.order[0].controller.state.value == "ready")
            await rig.click_text(".agentpanel .agent-chip", "Coder-task")
            await rig.wait_text(".agentpanel-run", "Frontend report.")
            await rig.capture(tmp_path / f"sub-agent-{size[0]}.png")
            await rig.click('[aria-label="切回主对话"]')
            await rig.wait_for(".agentpanel", 0)
            await rig.wait_for(".conversation-rail .agent-chip", 0)
            assert await rig.js("document.querySelector('.conversation-rail .agent-history-toggle').getAttribute('aria-expanded') === 'false'")
            await rig.click(".conversation-rail .agent-history-toggle")
            await rig.wait_for(".conversation-rail .agent-chip", 2)
            await rig.press(" ")
            await rig.wait_for(".conversation-rail .agent-chip", 0)
            await rig.press("Enter")
            await rig.wait_for(".conversation-rail .agent-chip", 2)
            await rig.wait_text(".conversation-column .transcript", "Team reports checked.")
            await rig.focus_composer()
            await rig.type("Draft for the main agent")
            await rig.click_text(".conversation-rail .agent-chip", "Runner-task")
            await rig.wait_text(".agentpanel-run", "Tests report.")
            await rig.press("Escape")
            await rig.wait_for(".agentpanel", 0)
            assert await rig.js("document.querySelector('.input').value") == "Draft for the main agent"
            assert not await rig.js("document.querySelector('.agentbar').textContent.includes('子任务')")
            assert await rig.exists(".planpanel") == with_plan
        finally:
            rig.plan.release('coder')
            rig.plan.release('runner')
            await rig.finish()

    run(scenario())


def test_team_receives_fusion_record_identities(tmp_path):
    async def scenario():
        rig = await open_rig(tmp_path)
        try:
            model = "chatgpt:gpt-6-luna"
            for key, value in {"fusionMain": "chatgpt:gpt-6.1-sol", "fusionWorkers": [model], "fusionLight": model}.items():
                await rig.core.call("settings.set", {"key": key, "value": value})
            await select_fusion(rig)

            units = [_unit(name, paths=[], review_required=False) for name in ('inventory', 'login')]
            rig.plan.script(_declare('complex', 'execute'), call('submit_work_plan', {'data': {'units': units}}),
                            call('submit_route', {}), call('delegate_task', {'unit': 'inventory'}),
                            report('Inventory expert result.'), report('Coverage expert result.'),
                            call('delegate_task', {'unit': 'login'}), report('Login expert result.'),
                            report('Login check.'), say('Identity reports checked.'))
            await rig.send("Check the three examples")
            await rig.wait_text(".conversation-column .transcript", "Identity reports checked.")
            conv = rig.core.order[0]
            agents = rig.core._agents_json(conv)
            assert [(a["fusionIdentity"], a["fusionModel"]) for a in agents] == [(identity, model) for identity in ("Coder", "Runner", "Coder", "Runner")]
            graph = ".conversation-rail .agent-flow"
            nest = f'{graph} [data-id="group:Coder"] button'
            await rig.wait_for(nest)
            assert await rig.text(nest + " .agent-flow-name") == "Coder"
            assert "2 位" in await rig.text(nest + " .agent-flow-model")
            assert await rig.exists(graph + ' [data-id="group:Runner"] button')
            assert await rig.count(graph + " .react-flow__node") == 3  # One root and two identity nests.
            await rig.click(nest)
            await rig.wait_for(graph + " .react-flow__node", 5)
            assert not await rig.exists(".agentpanel")
            nodes = graph + " .react-flow__node-dragon button"
            # The graph refits on the next animation frame after inserting its nodes.
            await wait_for(lambda: rig.js(f"""(() => {{
                const node = [...document.querySelectorAll({nodes!r})].find(e => e.textContent.includes('Coder-login'));
                if (!node) return false;
                const rect = node.getBoundingClientRect();
                return node.contains(document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2));
            }})()"""), 5, "the fitted Coder-login node is clickable")
            await rig.click_text(nodes, "Coder-login")
            await rig.wait_text(".agentpanel-run", "Login expert result.")
        finally:
            await rig.finish()

    run(scenario())
