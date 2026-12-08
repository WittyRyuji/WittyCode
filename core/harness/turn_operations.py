# --------------------------------------------------------------------------
# Info      :   Optional model operations bound by the owner of one turn.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Bind a schema and its handler together; an absent operation cannot run.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from collections.abc import Awaitable, Callable
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from core.harness.command_call import Call, Outcome


@dataclass(frozen=True)
class Operation:
    schema: dict[str, Any]
    invoke: Callable[[Call], Awaitable[Outcome]]
    allow_plan: bool
    expert_kind: str | None


class TurnOperations:
    def __init__(self) -> None:
        self._entries: dict[str, Operation] = {}
        self.guard: Callable[[Call, bool, bool], str] | None = None
        self.next_notice: Callable[[], Awaitable[str | None]] | None = None

    def add(
        self,
        schema: dict[str, Any],
        invoke: Callable[[Call], Awaitable[Outcome]],
        *,
        allow_plan: bool = True,
        expert_kind: str | None = None,
    ) -> None:
        name = schema["name"]
        if name in self._entries:
            raise ValueError(f"Duplicate turn operation: {name}")
        self._entries[name] = Operation(deepcopy(schema), invoke, allow_plan, expert_kind)

    def remove(self, name: str) -> None:
        self._entries.pop(name, None)

    def get(self, name: str) -> Operation | None:
        return self._entries.get(name)

    def declarations(self) -> list[dict[str, Any]]:
        return [deepcopy(op.schema) for op in self._entries.values()]
