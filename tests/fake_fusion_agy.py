# --------------------------------------------------------------------------
# Info      :   Antigravity wire configuration over the shared offline Fusion scenarios.
# Author    :   WittyCode contributors
# Date      :   2026-12-12
# Guide     :   No native runtime, account or model inference; MCP tools still execute through the real bridge.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import asyncio
import uuid

from tests import fake_agy, fake_devin
from tests.fake_fusion_factory import FactoryFake

fake_devin.MODELS = [
    (model, name, True, list(efforts), efforts[-1], None, False)
    for model, name, efforts in fake_agy.MODELS
]
fake_devin.MODES = [(mode, mode, mode) for mode in fake_agy.MODES]


class AntigravityFake(FactoryFake):
    def m_initialize(self, params):
        return {
            "protocolVersion": 1,
            "agentCapabilities": fake_agy.CAPABILITIES,
            "agentInfo": {"name": "Antigravity ACP Server", "version": "1.5.28"},
        }

    def options(self, session):
        return fake_agy.Fake.options(
            self,
            {
                "model": session["model"],
                "thought": session["thought_level"],
                "mode": session["mode"],
            },
        )

    def m_session_set_config_option(self, params):
        return fake_devin.Fake.m_session_set_config_option(self, params)

    async def m_session_new(self, params):
        result = fake_devin.Fake.m_session_new(self, params)
        row = self.state["sessions"].pop(result["sessionId"])
        ident = "agy-" + uuid.uuid4().hex
        row["mode"] = "default"
        self.state["sessions"][ident] = row
        self.save()
        await self.bridge(ident, params)
        return {"sessionId": ident, "configOptions": self.options(row)}

    async def approve_tool(self, sid, name, arguments):
        # This scripted runtime preauthorizes its configured MCP servers; WittyCode still authorizes each bridge call.
        assert name.startswith("mcp__wittycode-fusion__"), name


def serve():
    loop = asyncio.new_event_loop()
    loop.run_until_complete(AntigravityFake(loop).run())


if __name__ == "__main__":
    serve()
