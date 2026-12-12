# --------------------------------------------------------------------------
# Info      :   Structural dependencies of Fusion on its host and turn observer.
# Author    :   WittyCode contributors
# Date      :   2026-12-12
# Guide     :   A team consumes a live binding, never the concrete session implementation.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any, Protocol

from core.harness.attempt import RunHandle
from core.harness.command_call import Call
from core.harness.result import ExecutionFacts
from core.prompt.interaction import QuestionView
from core.provider.inference import Usage
from core.run_state import SessionState
from core.usage import Tokens


class TurnRecord(Protocol):
    start: int
    at: float
    finished: float | None
    status: str
    opening: str
    fusion_task: str
    fusion_kind: str
    fusion_plan: str
    fusion_outcome: str
    fusion_resume_source: str


class SavedHistory(Protocol):
    @property
    def items(self) -> Sequence[dict[str, Any]]: ...
    @property
    def turns(self) -> Sequence[TurnRecord]: ...
    @property
    def tools(self) -> dict[str, dict[str, Any]]: ...


class VisibleTurn(Protocol):
    fusion_outcome: str

    @property
    def running(self) -> bool: ...


class TeamHost(Protocol):
    session_id: str
    project: Path
    mode: str
    reasoning: str
    autonomy: str
    manager: Any
    state: SessionState
    slot: Any
    saved: Any
    checkpoints: Any
    transcript: Any
    _fusion_parent: TeamHost | None
    _close_requested: bool
    _fusion_debate: dict[str, Any]
    _outputs: Any

    @property
    def active_team(self) -> Any: ...
    @property
    def paused_team(self) -> Any: ...
    @property
    def usage(self) -> Tokens | None: ...
    @property
    def execution(self) -> RunHandle[None] | None: ...
    @property
    def _turn(self) -> Any: ...
    def _changed(self) -> None: ...
    def _add_usage(
        self, usage: Usage, *, measures_context: bool, counts_speed: bool, model: str
    ) -> None: ...
    async def _ensure_tools(self) -> Any: ...
    async def _ask_questions(self, call: Call, views: tuple[QuestionView, ...]) -> Any: ...
    def send_prompt(self, text: str, **options: Any) -> bool: ...
    def execution_facts(self, handle: RunHandle[None]) -> ExecutionFacts: ...
    async def close(self) -> None: ...


class AnswerStaging(Protocol):
    def preserve_answer(self) -> None: ...
    def history_grew(self, items: Sequence[dict[str, Any]]) -> None: ...
    def release_answer(self) -> None: ...
