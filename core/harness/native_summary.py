# --------------------------------------------------------------------------
# Info      :   Ask a native source session for a restricted handoff summary.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Only the bound source can issue a summary; it is not a user turn or a destination prompt.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable

from core.harness import compact
from core.harness.errors import WittyHarnessError
from core.provider.contracts import GuardedRunner, GuardedState
from core.provider.sources import GUARDED, source_for
from core.harness.switcher import SwitchError
from core.session.state import SessionState
from core.session.turn.record import ActivityBlock, TextBlockView, TurnStatus

NATIVE_SUMMARY = (
    "WittyCode model-switch compaction request. Summarise this conversation for the next model; "
    "do not continue the task, call tools, ask questions or change files.\n\n"
    + compact.INSTRUCTIONS
)


async def summarize(
    controller, window: int, *, restricted: str, current: Callable[[], bool]
) -> str:
    def require_source():
        if not current() or controller.state is not SessionState.READY:
            raise SwitchError("session.summary.not_ready")

    require_source()
    if not controller.transcript.turns:
        return ""
    if (
        controller.handoff is not None
        and controller.handoff.summary
        and not any(
            turn.user_block and turn.user_block.handoff for turn in controller.transcript.turns
        )
        and not any(tokens.total for tokens in controller.usage_series().values())
    ):
        return controller.handoff.summary

    autonomy = controller.autonomy
    before, accepted = None, False
    try:
        if not await controller.update_settings(autonomy=restricted):
            raise SwitchError("session.summary.permissions")
        require_source()
        before = controller.transcript.snapshot()
        controller.summarizing_switch = True
        accepted = controller.send_prompt(NATIVE_SUMMARY)
        if not accepted:
            raise SwitchError("session.summary.declined")
        turn = controller.transcript.active_turn
        async with asyncio.timeout(180):
            while controller.state is SessionState.RUNNING and current():
                await asyncio.sleep(0.05)
        require_source()
        if turn is None or turn.status is not TurnStatus.DONE:
            raise SwitchError("session.summary.failed")
        if any(isinstance(block, ActivityBlock) and block.tools for block in turn.blocks):
            raise SwitchError("session.summary.tool")
        result = "\n\n".join(
            block.text for block in turn.blocks if isinstance(block, TextBlockView)
        ).strip()
        if not result or (window and compact.estimate_text(result) > compact.budget(window) // 2):
            raise SwitchError("session.summary.window")
        return result
    except BaseException:
        if accepted and current() and controller.state is SessionState.RUNNING:
            await controller.interrupt()
        raise
    finally:
        if before is not None:
            controller.summarizing_switch = False
        if current():
            if accepted:
                controller.transcript.restore(before)
            if controller.state is SessionState.READY and not await controller.update_settings(
                autonomy=autonomy
            ):
                raise SwitchError("session.summary.restore")


def _summary(engine, root, project, request, *, advisory=False, before_prompt=None):
    profile = engine.guarded_profile
    runner: GuardedRunner = profile.create_runner(GuardedState())
    suffix = (
        "Do not call any tools. Respect the response format above."
        if advisory
        else "Do not call any tools. Return only the summary."
    )
    supplied = "\n\n".join(compact.render_parts(request.get("input", [])))
    return runner.summary(
        profile,
        root=root.resolve() / "fusion-acp" / ("summary-" + uuid.uuid4().hex),
        project=project,
        model=str(request["model"]).removeprefix(engine.session_profile.source.prefix),
        effort=request.get("reasoning", {}).get("effort", ""),
        prompt="\n\n".join((request.get("instructions", ""), suffix, supplied)),
        before_prompt=before_prompt,
    )


def native_advisory(engine, project, request):
    """The configured desktop reviewer uses a separate tool-free seat, never the live conversation."""
    return _summary(engine, engine.root, project, request, advisory=True)


def native_stream(controller, model, *, before_prompt=None, advisory=False):
    if not model.startswith(GUARDED):
        return None
    source = source_for(model)

    def send(request):
        engine = getattr(controller.manager, source.engine, None)
        if engine is None:
            raise WittyHarnessError("harness.request.not_sent", backend=source.id, sent="no")
        return _summary(
            engine,
            controller.manager.root,
            controller.project,
            request,
            advisory=advisory,
            before_prompt=before_prompt,
        )

    return send
