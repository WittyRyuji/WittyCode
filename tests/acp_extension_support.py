# --------------------------------------------------------------------------
# Info      :   Synthetic ACP extensions unrelated to any installed agent.
# Author    :   WittyCode contributors
# Date      :   2026-12-11
# Guide     :   The same wire profile exercises live, replay and guarded consumers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from core.provider.acp.items import AcpExtensions
from core.provider.inference import Usage


def decode_stats(params):
    counters = params.get("native", {}).get("counts")
    if counters is None:
        return None
    return Usage(
        input_tokens=counters["received"],
        cached_tokens=counters["reused"],
        output_tokens=counters["sent"],
    )


EXTENSIONS = AcpExtensions(
    tool_name=("native", "tool", "name"),
    timestamp=("native", "clock"),
    client_message=("native", "message", "id"),
    subagent=("native", "child"),
    permission_rule=("native", "permission", "reason"),
    editable_command=("native", "permission", "command"),
    terminal_exit_code=("native", "process", "exit"),
    usage_input=("native", "counts", "received"),
    usage_output=("native", "counts", "sent"),
    usage_cached=("native", "counts", "reused"),
    thinking_complete_method="native/thought_finished",
    thinking_milliseconds=("native", "elapsed"),
    stats_method="native/prompt_usage",
    stats_message=("native", "message", "id"),
    decode_stats=decode_stats,
)

STATS = {
    "native": {
        "message": {"id": "prompt-1"},
        "counts": {"received": 120, "reused": 30, "sent": 8},
    }
}

TOOL = {
    "sessionUpdate": "tool_call",
    "toolCallId": "opaque:37",
    "native": {"tool": {"name": "exec"}},
    "rawInput": {"command": "echo sample"},
    "status": "in_progress",
}

TOOL_DONE = {
    "sessionUpdate": "tool_call_update",
    "toolCallId": "opaque:37",
    "native": {"process": {"exit": 7}},
    "status": "completed",
    "content": [{"type": "content", "content": {"type": "text", "text": "sample"}}],
}
