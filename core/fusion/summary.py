# --------------------------------------------------------------------------
# Info      :   Tool-free, guarded ACP summary requests using the source model, never a cheaper…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-18
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Tool-free, guarded ACP summary requests using the source model, never a cheaper fallback."""

from __future__ import annotations

from types import SimpleNamespace
import uuid

from core.provider.openai.errors import ChatGPTError
from core.provider.inference import Finished, Started, TextDone, Usage
from core.provider.acp.items import prompt_blocks, wire_value
from core.provider.acp.options import current_value
from core.provider.acp.values import CANCELLED
from core.fusion.acp import AcpRun
from core.harness.compact import render_parts
from core.session.meter.token_count import Tokens


class AcpSummary(AcpRun):
    """Ephemeral native session: no task tools, no persisted main-session checkpoint and no execution replay."""

    acp_args = ("--agent-type", "summarizer")
    tool_free = True
    persist_session = False

    def __init__(self, manager, *, before_prompt=None, advisory: bool = False):
        self.before_prompt = before_prompt
        self.advisory = advisory
        host = SimpleNamespace(
            manager=manager,
            session_id="summary-" + uuid.uuid4().hex,
            saved=SimpleNamespace(origin={}),
        )
        super().__init__(host)
        self.tools = SimpleNamespace(declarations=lambda: [])
        self.answer = ""
        self.summary_active = False

    async def _request(self, method, params, request_id):
        return CANCELLED

    def _notify(self, method, params):
        if (
            not self.summary_active
            or not isinstance(params, dict)
            or params.get("sessionId") != self.session
        ):
            return
        if self.extensions.decode_stats is not None and method == self.extensions.stats_method:
            key = wire_value(params, self.extensions.stats_message)
            if isinstance(key, str) and (usage := self.extensions.decode_stats(params)) is not None:
                self._usage[key] = usage.tokens()
        elif method == "session/update":
            update = params.get("update", {})
            if update.get("sessionUpdate") == "agent_message_chunk":
                text = update.get("content", {}).get("text", "")
                if isinstance(text, str):
                    self.answer += text
            elif update.get("sessionUpdate") == "tool_call":
                self.violation = "摘要请求尝试调用工具，已停止；原模型和历史保留。"
                self._stop()

    async def stream(self, request):
        try:
            await self._open()
            model = request["model"].removeprefix("devin:")
            options = await self.client.request(
                "session/set_config_option",
                {
                    "sessionId": self.session,
                    "configId": "model",
                    "value": model,
                },
                timeout=30,
            )
            if current_value(options.get("configOptions"), "model") != model:
                raise ChatGPTError("ACP 未确认用于压缩的原模型，未切换。", code="compaction")
            effort = request.get("reasoning", {}).get("effort")
            if effort:
                options = await self.client.request(
                    "session/set_config_option",
                    {
                        "sessionId": self.session,
                        "configId": "thought_level",
                        "value": effort,
                    },
                    timeout=30,
                )
                if current_value(options.get("configOptions"), "thought_level") != effort:
                    raise ChatGPTError("ACP 未确认摘要思考档位，未切换。", code="compaction")
            suffix = (
                "Do not call any tools. Respect the response format above."
                if self.advisory
                else "Do not call any tools. Return only the summary."
            )
            supplied = "\n\n".join(render_parts(request.get("input", [])))
            prompt = request.get("instructions", "") + "\n\n" + suffix + "\n\n" + supplied
            if self.before_prompt is not None and not self.before_prompt():
                return
            self.summary_active = True
            yield Started()
            result = await self.client.request(
                "session/prompt",
                {
                    "sessionId": self.session,
                    "prompt": prompt_blocks(prompt),
                },
                timeout=180,
            )
            if self.violation:
                raise ChatGPTError(self.violation, code="compaction")
            if result.get("stopReason") != "end_turn" or not self.answer.strip():
                raise ChatGPTError("ACP 摘要未完成，原模型和历史保留。", code="compaction")
            tokens = Tokens()
            for more in self._usage.values():
                tokens = tokens.plus(more)
            usage = (
                Usage(
                    input_tokens=tokens.input_tokens
                    + tokens.cache_read_tokens
                    + (tokens.cache_creation_tokens or 0),
                    output_tokens=tokens.output_tokens,
                    cached_tokens=tokens.cache_read_tokens,
                    cache_write_tokens=tokens.cache_creation_tokens,
                )
                if self._usage
                else None
            )
            yield TextDone("summary", self.answer.strip())
            yield Finished(usage)
        finally:
            self.summary_active = False
            await self.close()


def devin_advisory(engine, root, request):
    """The configured desktop reviewer uses a separate tool-free seat, never the live ACP conversation."""
    return AcpSummary(SimpleNamespace(devin=engine, root=root), advisory=True).stream(request)


def native_stream(controller, model, *, before_prompt=None):
    """Supply the native adapter while neutral side requests own the common stream routing."""
    if model.startswith("factory:"):
        from core.fusion.factory_seat import summary

        return lambda request: summary(controller, request, before_prompt)
    if model.startswith("devin:"):
        return lambda request: AcpSummary(controller.manager, before_prompt=before_prompt).stream(
            request
        )
    return None
