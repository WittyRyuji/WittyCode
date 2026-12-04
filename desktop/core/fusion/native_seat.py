# --------------------------------------------------------------------------
# Info      :   Own the native adapter bound to a guarded Fusion seat.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Binding selects an executor; it never sends a prompt.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""A single-agent native provider does not use this Fusion tool bridge."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from functools import partial
from typing import TYPE_CHECKING

from core.fusion.backends import GUARDED
from core.harness.result import TurnEnd
from core.provider.openai.errors import ChatGPTError

if TYPE_CHECKING:
    from desktop.core.fusion.acp import AcpRun
    from desktop.core.session.conversation import HarnessSession


class NativeSeat:
    """Keep a native context across eligible turns, but retire its process on handoff."""

    def __init__(self) -> None:
        self.acp: AcpRun | None = None

    def bind(
        self, model: str, host: HarnessSession, *, active: bool
    ) -> Callable[..., Awaitable[TurnEnd]] | None:
        if not model.startswith(GUARDED):
            return None
        if not active:
            raise ChatGPTError("ACP 工具桥只用于 Fusion 会话。", code="fusion_acp")
        if model.startswith("factory:"):
            from desktop.core.fusion.factory_seat import run

            return partial(run, host)
        from desktop.core.fusion.acp import AcpRun

        self.acp = self.acp or AcpRun(host)
        return self.acp.run

    def arm_idle(self) -> None:
        if self.acp is not None:
            self.acp.arm_idle()

    async def close(self) -> None:
        if self.acp is not None:
            await self.acp.close()
