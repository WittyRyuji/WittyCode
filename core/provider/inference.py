# --------------------------------------------------------------------------
# Info      :   Define the neutral stream events and common inference envelope.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Adapters supply wire-specific encoders and negotiate capabilities.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Inference messages exchanged between provider bindings and Harness."""

from __future__ import annotations

import copy
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from core.usage import Tokens


@dataclass(frozen=True, slots=True)
class Shape:
    """What the request looks like where the service's rules are not documented precisely."""

    flat_tools: bool = True
    """Tools as plain top-level ``function`` entries (what Codex sends for its own tools); else grouped in a namespace."""
    encrypted_reasoning: bool = True
    """Ask for ``reasoning.encrypted_content`` so reasoning items can be sent back (needed with ``store: false``)."""
    reasoning_summary: str | None = "auto"
    """``reasoning.summary``: the readable summary shown while the model thinks (``None``: do not ask)."""
    parallel_tool_calls: bool = True
    cache_key: bool = False
    """Optional cache-accounting isolation. GPT-5.6+ routes automatically; a changing key can prevent reuse."""
    cache_developer_instructions: bool = True
    """On GPT-6.2+, send reusable instructions as the first developer message instead of a top-level field."""
    session_header: bool = True
    """Route ChatGPT Plan requests for the same conversation using the ``session_id`` header."""


@dataclass(frozen=True, slots=True)
class Usage:
    input_tokens: int = 0
    """All input tokens of the request, cached ones included."""
    cached_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    cache_write_tokens: int | None = None
    """Input tokens written into the cache, when reported; included in ``input_tokens``."""

    @classmethod
    def of(cls, raw: Any) -> Usage | None:
        if not isinstance(raw, Mapping):
            return None
        details_in = raw.get("input_tokens_details")
        details_out = raw.get("output_tokens_details")
        return cls(
            _count(raw.get("input_tokens")),
            _count(details_in.get("cached_tokens")) if isinstance(details_in, Mapping) else 0,
            _count(raw.get("output_tokens")),
            _count(details_out.get("reasoning_tokens")) if isinstance(details_out, Mapping) else 0,
            _count(details_in["cache_write_tokens"])
            if isinstance(details_in, Mapping) and "cache_write_tokens" in details_in
            else None,
        )

    def tokens(self) -> Tokens:
        """The page's disjoint counters: ordinary input, output, cache write and cache read."""
        written = self.cache_write_tokens or 0
        return Tokens(
            max(self.input_tokens - self.cached_tokens - written, 0),
            self.output_tokens,
            self.cache_write_tokens,
            self.cached_tokens,
        )

    @property
    def context(self) -> int:
        """What the next request starts from: this request's input and the answer to it."""
        return self.input_tokens + self.output_tokens


def _count(value: Any) -> int:
    return (
        int(value)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0
        else 0
    )


# ---------------------------------------------------------------------- events


@dataclass(frozen=True, slots=True)
class TextDelta:
    item_id: str
    text: str


@dataclass(frozen=True, slots=True)
class TextDone:
    item_id: str
    text: str


@dataclass(frozen=True, slots=True)
class ReasoningDelta:
    item_id: str
    text: str


@dataclass(frozen=True, slots=True)
class ReasoningDone:
    item_id: str
    text: str


@dataclass(frozen=True, slots=True)
class CallBegun:
    item_id: str
    call_id: str
    name: str


@dataclass(frozen=True, slots=True)
class CallDone:
    item_id: str
    call_id: str
    name: str
    arguments: str
    """The JSON text the model wrote (it may be invalid: the loop tells the model so)."""


@dataclass(frozen=True, slots=True)
class ItemDone:
    """A finished output item exactly as the server sent it."""

    item: dict[str, Any]


@dataclass(frozen=True, slots=True)
class Finished:
    usage: Usage | None
    response_id: str = ""
    incomplete: str = ""
    """Why the answer stopped short (``max_output_tokens``, ``content_filter``); empty: it completed."""
    diagnostics: dict[str, Any] = field(default_factory=dict)
    """Response-level diagnostics, kept separate from replayable output items."""


@dataclass(frozen=True, slots=True)
class Started:
    """The server acknowledged this request: a later stream failure must not resend it blindly."""


Event = (
    Started
    | TextDelta
    | TextDone
    | ReasoningDelta
    | ReasoningDone
    | CallBegun
    | CallDone
    | ItemDone
    | Finished
)


ToolEncoder = Callable[[Sequence[Mapping[str, Any]], Shape], list[dict[str, Any]]]


def declare_tools(tools: Sequence[Mapping[str, Any]], shape: Shape) -> list[dict[str, Any]]:
    """Encode the default neutral function declarations with the negotiated packing."""

    functions = [
        {
            "type": "function",
            "name": tool["name"],
            "description": tool.get("description", ""),
            "parameters": dict(tool.get("parameters") or {"type": "object", "properties": {}}),
            **({"strict": tool["strict"]} if tool.get("strict") is not None else {}),
        }
        for tool in tools
    ]
    if shape.flat_tools or not functions:
        return functions
    return [
        {
            "type": "namespace",
            "name": "wittycode",
            "description": "Tools for working in the user's project.",
            "tools": functions,
        }
    ]


def forced_function(request: Mapping[str, Any]) -> str | None:
    """Read a named function choice from the common Responses-shaped envelope."""
    choice = request.get("tool_choice")
    if isinstance(choice, Mapping) and choice.get("type") == "function":
        return choice["name"]
    return None


def developer_message(text: str) -> dict[str, Any]:
    """Reusable instructions as a leading developer message: cached like the rest of ``input`` on GPT-6.2+."""
    return {
        "type": "message",
        "role": "developer",
        "content": [{"type": "input_text", "text": text}],
    }


def build_request(
    *,
    model: str,
    instructions: str,
    items: Sequence[Mapping[str, Any]],
    tools: Sequence[Mapping[str, Any]],
    reasoning: str | None,
    shape: Shape = Shape(),
    conversation: str = "",
    encode_tools: ToolEncoder = declare_tools,
    cache_developer: Callable[[str], bool] | None = None,
) -> dict[str, Any]:
    """Assemble the common inference envelope using adapter-supplied wire choices."""

    request: dict[str, Any] = {"model": model}
    inputs = [dict(item) for item in items]
    if (
        shape.cache_developer_instructions
        and cache_developer is not None
        and cache_developer(model)
    ):
        # GPT-6.2+ appends top-level instructions after the cacheable prefix. The Plan Responses endpoint
        # documents requests without that field, so omit it rather than sending an uncached placeholder.
        if instructions:
            inputs.insert(0, developer_message(instructions))
    else:
        request["instructions"] = instructions
    request.update(input=inputs, store=False, stream=True)
    if tools:
        request["tools"] = encode_tools(tools, shape)
        request["tool_choice"] = "auto"
        request["parallel_tool_calls"] = shape.parallel_tool_calls
    options: dict[str, Any] = {}
    if (
        reasoning and reasoning != "off"
    ):  # ("off" is a choice of the menu, not a level the API knows)
        options["effort"] = reasoning
    if shape.reasoning_summary:
        options["summary"] = shape.reasoning_summary
    if options:
        request["reasoning"] = options
    if reasoning == "off" and model.startswith("api:"):
        request["wc_reasoning_effort"] = (
            "off"  # internal only; API adapters must not lose an explicit disable
        )
    if shape.encrypted_reasoning:
        request["include"] = ["reasoning.encrypted_content"]
    if shape.cache_key and conversation:
        request["prompt_cache_key"] = conversation
    if shape.session_header and conversation:
        request["wc_session"] = (
            conversation  # internal only; the Plan transport sends it as a header
        )
    return request


def history_item(item: Mapping[str, Any]) -> dict[str, Any] | None:
    """Replay complete output items, not id references. Do not rebuild them from a field whitelist.

    Unencrypted Responses reasoning cannot be replayed; adapter-local thoughts (including a signature with no visible
    text) remain available to their original provider. Transport cleanup belongs to ``for_responses``.
    """
    if item.get("type") == "reasoning" and not any(
        item.get(key) for key in ("encrypted_content", "wc_reasoning", "wc_signature", "wc_data")
    ):
        return None
    return copy.deepcopy(dict(item)) if item.get("type") else None


def call_output(call_id: str, output: str) -> dict[str, Any]:
    """Pair a model call with its retained textual result."""

    return {"type": "function_call_output", "call_id": call_id, "output": output}
