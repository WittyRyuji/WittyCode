# --------------------------------------------------------------------------
# Info      :   Model-free Factory ACP peer with a real private MCP child.
# Author    :   WittyCode contributors
# Date      :   2026-12-11
# Guide     :   Imported by tests only; product code never imports it.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Factory wire aliases over the common scripted ACP lifecycle."""

import asyncio
import json
import os
from pathlib import Path
import sys
import uuid

from core.fusion.native.tool_bridge import PREFIX, SERVER
from core.session.title import FIRST_SYSTEM, SYSTEM
from tests import fake_devin
from tests.fake_fusion_acp import GuardedFake

fake_devin.MODELS = [
    ("adaptive", "Adaptive", True, [], "", 64000, False),
    ("demo-wire", "Factory Wire", True, ["low", "medium"], "low", 64000, False),
]
fake_devin.MODES = [("normal", "Normal", "Ask before running tools")]


class FactoryFake(GuardedFake):
    def __init__(self, loop):
        super().__init__(loop)
        self.manifests = {}
        self.actions = {}

    def m_initialize(self, params):
        super().m_initialize(params)
        return {
            "protocolVersion": 1,
            "agentInfo": {"name": "Factory CLI", "version": "1.31.0"},
            "agentCapabilities": json.loads(os.environ["FAKE_FACTORY_CAPABILITIES"])
            if "FAKE_FACTORY_CAPABILITIES" in os.environ
            else {
                "loadSession": True,
                "promptCapabilities": {"image": True, "embeddedContext": True},
                "_meta": {"factory": {"promptWhileRunning": True}},
            },
        }

    def m__factory_models_list(self, params):
        return {
            "models": [
                {
                    "id": "demo-wire",
                    "displayName": "Factory Wire",
                    "contextWindow": 64000,
                    "supportedReasoningEfforts": ["low", "medium"],
                    "defaultReasoningEffort": "low",
                }
            ]
        }

    def m_auth_status(self, params):
        return {"state": "authenticated"}

    def options(self, session):
        options = super().options(session)
        for option in options:
            if option["id"] == "thought_level":
                option["id"] = "reasoning_effort"
        return options

    def m_session_set_config_option(self, params):
        if params["configId"] == "reasoning_effort":
            params = {**params, "configId": "thought_level"}
        return super().m_session_set_config_option(params)

    async def m_session_new(self, params):
        result = fake_devin.Fake.m_session_new(self, params)
        previous = result["sessionId"]
        sid = "factory-" + uuid.uuid4().hex
        session = self.state["sessions"].pop(previous)
        session["mode"] = "normal"
        self.state["sessions"][sid] = session
        result.update(sessionId=sid, configOptions=self.options(session))
        result["modes"]["currentModeId"] = "normal"
        self.save()
        await self.bridge(sid, params)
        return result

    async def bridge(self, sid, params):
        if not params.get("mcpServers"):
            return
        await super().bridge(sid, params)
        self.manifests[sid] = [
            item["name"] for item in (await self.mcp(sid, "tools/list", {}))["result"]["tools"]
        ]

    async def approve_tool(self, sid, name, arguments):
        if name.startswith(PREFIX):
            name = SERVER + "___" + name.removeprefix(PREFIX)
        return await super().approve_tool(sid, name, arguments)

    def update(self, sid, update, *, record=True):
        update = dict(update)
        metadata = update.pop("_meta", {})
        if name := metadata.get("cognition.ai/inferenceToolName"):
            update["name"] = name
        if update.get("sessionUpdate") == "agent_message_chunk":
            action = self.actions.get(sid)
            answers = {
                "title": "线协议验收",
                "summary": "Factory handoff summary.",
                "observer": '{"stuck":true,"confidence":0.97}',
                "debate": "The local evidence is incomplete.",
                "answer": "Factory local answer.",
            }
            if action in answers:
                update["content"] = {"type": "text", "text": answers[action]}
        return super().update(sid, update, record=record)

    async def run_turn(self, sid, session, turn, text):
        current = text.rsplit("Current request:\n", 1)[-1]
        tools = self.manifests.get(sid, [])
        if not tools:
            action = (
                "title"
                if text.startswith((FIRST_SYSTEM, SYSTEM))
                else "advisory"
                if text.startswith("Assess the finished deliverable")
                else "observer"
                if "Assess whether the expert is stuck" in text
                else "debate"
                if "You are the L2 adversarial seat" in text
                else "summary"
            )
        elif "[drop-wire]" in current:
            action = "disconnect"
        elif "[fusion-steer]" in current:
            action = "steer"
        elif "Work order task." in current or any(
            marker in current
            for marker in (
                "[fusion-read]",
                "[fusion-recheck]",
                "[fusion-matrix-evidence]",
                "[fusion-frozen-recheck]",
            )
        ):
            action = (
                "recovered"
                if any(
                    marker in current
                    for marker in (
                        "Continue only this incomplete check.",
                        "Supplement the missing evidence only",
                    )
                )
                else "expert"
            )
        elif any(
            marker in current
            for marker in (
                "[fusion-matrix] ",
                "[fusion-frozen-matrix] ",
                "[fusion-v12-matrix] ",
                "[fusion-v12-batch] ",
                "Fusion work-order notification",
            )
        ):
            action = "delegate"
        else:
            action = "answer"
        self.actions[sid] = action
        root = Path(os.environ["FAKE_FACTORY_RECORDS"])
        root.mkdir(parents=True, exist_ok=True)
        (root / (sid + "-" + uuid.uuid4().hex + ".turn")).write_text(
            json.dumps(
                {
                    "action": action,
                    "prompt": text,
                    "model": session["model"],
                    "effort": session["thought_level"],
                    "tools": tools,
                    "session": sid,
                    "pid": os.getpid(),
                    "cwd": os.getcwd(),
                    "launch_marker": os.environ.get("FAKE_GUARDED_LAUNCH_MARKER"),
                }
            ),
            encoding="utf-8",
        )
        if action == "disconnect":
            for child in self.bridges.values():
                if child.returncode is None:
                    child.terminate()
                await child.wait()
            os._exit(0)
        await super().run_turn(sid, session, turn, text)


def serve():
    if sys.argv[1:] == ["--version"]:
        print("1.31.0")
        return
    loop = asyncio.new_event_loop()
    loop.run_until_complete(FactoryFake(loop).run())


if __name__ == "__main__":
    serve()
