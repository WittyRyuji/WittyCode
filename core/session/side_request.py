# --------------------------------------------------------------------------
# Info      :   One small WittyHarness request that is not part of any conversation…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""One small WittyHarness request that is not part of any conversation: nothing is sent to the user's
conversation, nothing is stored (``store: false``), nothing is left in a list. The memory curator uses it to ask what a
turn holds that is worth keeping."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable
from typing import TYPE_CHECKING

from core.provider.sources import source_for
from core.provider.inference import Finished, TextDelta, TextDone, Usage
from core.prompt.input import user_message

if TYPE_CHECKING:
    from core.session.harness_engine import ModelSessionEngine

log = logging.getLogger(__name__)

PREFERRED_MODEL = "gpt-6-luna"
"""The fast model of the plan (``models.FALLBACK_MODELS``): a one-off question does not need the workhorse."""
SYSTEM = "You are a careful assistant. Follow the instructions in the user message exactly and answer in the requested format."
SECONDS = 90.0


async def ask(
    engine: ModelSessionEngine,
    prompt: str,
    *,
    timeout: float = SECONDS,
    model_id: str = "",
    instructions: str = SYSTEM,
    on_usage: Callable[[Usage, str], None] | None = None,
    reasoning=None,
    speed_model: str = "",
) -> str | None:
    """The model's answer to ``prompt``, or ``None`` when the plan cannot be used now (not signed in, no permission, an
    error: the reason is only logged, it is not the user's turn that failed)."""
    from core.provider.api import is_api_model

    api = is_api_model(model_id)
    if not api:
        account = engine.subscription.snapshot()
        if account.get("auth") != "signed-in" or not account.get("planEnabled"):
            return None
    try:
        if model_id:
            model = engine.model_info(model_id)
            if model is None:
                return None
        else:
            models = await engine.list_models()
            model = next((m for m in models if m.id == PREFERRED_MODEL), None) or (
                models[0] if models else None
            )
            if model is None:
                return None
        effort = reasoning or ("low" if "low" in model.efforts else None)
        request = engine.prepare_request(
            model=model_id or model.id,
            instructions=instructions,
            items=[user_message(prompt)],
            tools=[],
            reasoning=effort,
            shape=engine.shape,
        )
        text = ""
        if speed_model:
            speed = await engine.plan_directory.configured_service_tier(speed_model)
            if speed.model != model_id:
                return None
            stream = engine.stream(request, speed=speed)
        else:
            stream = engine.stream(request)
        try:
            async with asyncio.timeout(timeout):
                async for event in stream:
                    if isinstance(event, TextDelta):
                        text += event.text
                    elif isinstance(event, TextDone):
                        text = event.text or text
                    elif isinstance(event, Finished):
                        if event.usage is not None:
                            (on_usage or engine.record_side_usage)(
                                event.usage, model_id or model.id
                            )
                        if event.incomplete:
                            return None
                        break
                else:
                    return None  # A truncated side answer cannot authorize a title or memory write.
        finally:
            close = getattr(stream, "aclose", None)
            if close is not None:
                with contextlib.suppress(Exception):
                    await close()
        return text.strip() or None
    except asyncio.CancelledError:
        raise
    except Exception:
        source = source_for(model_id)
        log.info(
            "WittyHarness side request failed (source=%s)",
            source.id if source else ("unknown" if model_id else "chatgpt"),
        )
        return None
