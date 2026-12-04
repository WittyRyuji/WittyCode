# --------------------------------------------------------------------------
# Info      :   Decide candidate-answer continuations from Fusion evidence.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Request another step of the existing binding, never start a new turn.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Fusion consumes an execution result without controlling the execution task."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from desktop.core.fusion.recovery import progress_stamp
from desktop.core.harness.runtime import TurnEnd

if TYPE_CHECKING:
    from desktop.core.fusion.runtime import AcceptanceVerdict, FusionRuntime


async def finish_answer(
    fusion: FusionRuntime,
    end: TurnEnd,
    *,
    planning: bool,
    step_limit: Callable[[], int],
    continue_turn: Callable[[str, int], Awaitable[TurnEnd]],
    release_answer: Callable[[], None],
) -> tuple[TurnEnd, AcceptanceVerdict | None]:
    """Release the answer and retain the separate verdict once no new evidence can be requested."""

    verdict = None if planning else fusion.acceptance_verdict()
    seen: set[str] = set()
    while verdict is not None and end.reason == "done" and end.steps < step_limit():
        continuation = verdict.continuation() if verdict.missing else ""
        if not continuation:
            break
        _, bound = fusion.recovery_plan()
        stamp = progress_stamp(bound) if bound is not None and verdict.unit_plan else ""
        if stamp in seen:
            break
        seen.add(stamp)
        continuation += (
            " Then end with the answer to the user request, not with a report of these steps."
        )
        end = await continue_turn(continuation, end.steps)
        verdict = fusion.acceptance_verdict()
    release_answer()
    if verdict is not None:
        await fusion.retain_verdict(verdict)
    await fusion.settle_main_ratings()
    return end, verdict
