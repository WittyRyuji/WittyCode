# --------------------------------------------------------------------------
# Info      :   Compare expert portraits in Electron with the original pixel maps.
# Author    :   WittyCode contributors
# Date      :   2026-12-13
# Guide     :   Run in the managed UI suite with synthetic session events.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Compare the actual Electron composite to the independent pixel maps, not the DOM or the status glyph."""

import asyncio
import json
import os
import subprocess
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image, ImageColor

from tests.e2e_models import new_conversation
from tests.electron_support import open_rig, run
from tests.ui_support import wait_for

pytestmark = pytest.mark.ui


def source_frames(agents):
    output = subprocess.check_output(
        [
            "node",
            "--input-type=module",
            "-e",
            """
            import { dragonFrames, dragonColours, dragonPalette } from './desktop/frontend/src/lib/dragonSprites.ts';
            const statuses = ['pending','working','waiting','stopped','failed','done'];
            const frames = JSON.parse(process.argv[1]).map(({id, fusionRole: role}) =>
              Object.fromEntries(statuses.map(status => [status, {
                frames: dragonFrames(role, status), colours: dragonColours(dragonPalette(role, id), status),
              }])));
            console.log(JSON.stringify(frames));
            """,
            json.dumps(agents),
        ],
        cwd=Path(__file__).resolve().parents[1],
    )
    return json.loads(output)


async def capture(rig, graph=False):
    selector = "button.agent-flow-character" if graph else ".agent-chip"
    width, rects = await rig.js(f"""(async () => {{
        await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
        return [innerWidth, [...document.querySelectorAll('{selector}')].map(node => {{
            const name = node.querySelector('.agent-name,.agent-flow-name').textContent;
            const {{left,top,right,bottom}} = node.querySelector('.dragon-sprite').getBoundingClientRect();
            return [name, [left,top,right,bottom]];
        }})];
    }})()""")
    shot = Image.open(BytesIO(await rig.capture_png())).convert("RGB")
    scale = shot.width / width
    return {
        name: shot.crop(tuple(round(v * scale) for v in rect)).resize(
            (16, 16), Image.Resampling.NEAREST
        )
        for name, rect in rects
    }


def frame_index(source, image, label):
    palette = {key: ImageColor.getrgb(value) for key, value in source["colours"].items()}
    pixels = list(image.get_flattened_data())
    missing = []
    for rows in source["frames"]:
        frame = "".join(rows)
        assert all(k in frame for k in "KBL")
        missing.append(
            sum(rgb != palette[k] for k, rgb in zip(frame, pixels, strict=True) if k != ".")
        )
    assert min(missing) == 0, (label, "mismatched pixels by source tick", missing)
    return missing.index(0)


def test_expert_portraits_survive_creation_state_changes_and_reduced_motion(tmp_path):
    async def scenario():
        rig = await open_rig(tmp_path, size=(1440, 1120))
        await new_conversation(rig)
        await rig.reduced_motion(False)
        agents = [
            dict(
                id=f"expert-{i}",
                name=f"Expert {i}",
                role=role,
                fusionRole=role,
                startedAt=i,
                finishedAt=None,
                task="Check",
                tokens=None,
                model="local",
                effort="",
            )
            for i, role in enumerate(("worker", "light", "main"))
        ]
        sources = source_frames(agents)
        evidence = Path(os.environ.get("WITTYCODE_TEST_EVIDENCE", tmp_path))
        samples = {}

        async def show(*states):
            rows = [dict(agent, status=status) for agent, status in zip(agents, states)]
            rig.core.emit("session", {"id": rig.core.order[0].cid, "patch": {"agents": rows}})
            await rig.wait_text(".agentbar-count", str(len(rows)))
            if any(state in {"failed", "done", "stopped"} for state in states):
                await rig.wait_for(".agent-history-toggle")
                if await rig.exists(".agent-history-toggle[aria-expanded=false]"):
                    await rig.click(".agent-history-toggle")
            for state in set(states):
                await rig.wait_for(f".agent-chip.{state}", states.count(state))

        async def check(label, *states, graph=False):
            images = await capture(rig, graph)
            indices = [
                frame_index(sources[i][state], images[agents[i]["name"]], (label, i, state))
                for i, state in enumerate(states)
            ]
            samples[label] = indices
            return images

        # Simulate one unavailable canvas export on the first expert, not a change to any displayed image or CSS.
        await rig.js("""(() => {
            const exportImage = HTMLCanvasElement.prototype.toDataURL;
            HTMLCanvasElement.prototype.toDataURL = function(...args) {
                if (this.height === 16 && this.width === 96) return 'data:,';
                return exportImage.apply(this, args);
            };
            window.restoreCanvas = () => { HTMLCanvasElement.prototype.toDataURL = exportImage; };
        })()""")
        await show("pending")
        await rig.js("window.restoreCanvas()")
        await show("pending", "pending")
        await rig.shot(".agentbar", evidence / "dragon-creation.png")
        await check("created", "pending", "pending")
        await rig.wait_for("button.agent-flow-character .dragon-sprite", 2)
        await check("graph", "pending", "pending", graph=True)
        moving = ("working",) * 3
        await show(*moving)
        # Working has no status glyph. Prove the body moves during unassisted playback.
        poses = [{} for _ in agents]

        async def playing():
            images = await check("playing", *moving)
            for i, index in enumerate(samples["playing"]):
                poses[i][index] = images[agents[i]["name"]]
            return all(0 in pair and 1 in pair for pair in poses)

        await wait_for(playing, 5, "each working dragon standing and bobbing")
        strip = Image.new("RGB", (32, 16 * len(agents)))
        for i, pair in enumerate(poses):
            for pose in (0, 1):
                strip.paste(pair[pose], (16 * pose, 16 * i))
        strip.resize((192, 96 * len(agents)), Image.Resampling.NEAREST).save(
            evidence / "dragon-motion.png"
        )
        for tick in range(6):
            await rig.js(f"""document.querySelectorAll('.agent-chip .dragon-sprite').forEach(node => {{
                const anim = node.getAnimations()[0]; anim.pause();
                anim.currentTime = anim.effect.getTiming().duration * ({tick} + 0.5) / 6;
            }})""")
            await check(f"working-{tick}", *moving)
        for i in range(len(agents)):
            assert [samples[f"working-{t}"][i] for t in range(6)] == [0, 1, 0, 1, 0, 5]
        await rig.js(
            "document.querySelectorAll('.agent-chip .dragon-sprite').forEach(n => n.getAnimations()[0].play())"
        )
        for states in [("waiting", "failed", "stopped"), ("done", "done", "done"), moving]:
            await show(*states)
            await check(states[0], *states)
        await rig.reduced_motion(True)
        assert await rig.js("matchMedia('(prefers-reduced-motion: reduce)').matches")
        first = await check("reduced", *moving)
        await asyncio.sleep(0.25)
        later = await check("reduced-later", *moving)
        assert samples["reduced"] == samples["reduced-later"] == [0, 0, 0]
        assert all(first[name].tobytes() == later[name].tobytes() for name in first)
        await rig.shot(".agentbar", evidence / "dragon-reduced.png")
        (evidence / "dragon-frames.json").write_text(json.dumps(samples), encoding="utf8")
        await rig.finish()

    run(scenario())
