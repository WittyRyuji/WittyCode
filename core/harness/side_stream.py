# --------------------------------------------------------------------------
# Info      :   Route side requests through neutral inference contracts.
# Author    :   WittyCode contributors
# Date      :   2026-12-10
# Guide     :   Native adapters are supplied by the caller until provider migration completes.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Side requests share routing and accounting without a supplier's request builder."""

import time

from core.error.base import WittyError
from core.harness.errors import WittyHarnessError
from core.provider.errors import classify
from core.provider.inference import CallBegun, CallDone, Finished, TextDone, forced_function


def seat_stream(controller, model, *, before_prompt=None, native=None):
    stream = native(controller, model, before_prompt=before_prompt) if native else None
    return stream if stream is not None else controller.manager.stream


async def request(stream, body, *, on_request=None, action=None):
    started = time.monotonic()
    response, failed, events = None, True, None
    required = forced_function(body)
    texts, calls = [], []
    started_calls = set()
    try:
        events = stream(body)
        async for event in events:
            if isinstance(event, TextDone):
                texts.append(event.text)
            elif isinstance(event, CallBegun) and required:
                started_calls.add((event.call_id, event.name))
            elif isinstance(event, CallDone) and (required or event.name == action):
                calls.append(event)
            elif isinstance(event, Finished):
                response = event
                break
        if response is None:
            raise WittyHarnessError("harness.request.failed")
        if required and (
            response.incomplete
            or len(calls) != 1
            or calls[0].name != required
            or started_calls - {(calls[0].call_id, required)}
        ):
            raise WittyHarnessError("harness.request.failed")
        failed = False
        return "\n".join([call.arguments for call in calls] if calls else texts).strip()
    except WittyError:
        raise
    except Exception as error:
        converted = classify(error)
        if converted is None:
            raise
        sent, detail = converted
        raise WittyHarnessError(
            "harness.request.not_sent" if sent == "no" else "harness.request.failed",
            sent=sent,
            detail=detail,
        ) from None
    finally:
        try:
            if on_request is not None:
                on_request(body, response, time.monotonic() - started, failed)
        finally:
            close = getattr(events, "aclose", None)
            if close is not None:
                await close()
