# --------------------------------------------------------------------------
# Info      :   A goal the user gave a conversation (``/goal <text>``): the model works toward it…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""A goal the user gave a conversation (``/goal <text>``): the model works toward it turn after turn, on its own, on any engine.

The goal is carried by the messages, so nothing here depends on how an engine runs its turns. The first message is the goal
with a note on how to end it; after each turn ``step`` reads the last line of the model's last message (``GOAL: DONE`` when
the goal is really met, ``GOAL: BLOCKED …`` when it cannot go on without the user) and decides: another turn, whose message
puts the goal in front of the model again and asks it to check the result against it (the model is the judge, in the
conversation that holds all the work), or the end of the goal with a sentence for the user. Three things end it without the
model's say: a round limit, two rounds in a row in which the model touched no tool and said nothing of being done (it is
talking, not working), and a stop or failed turn on the bound session. Nothing asks the model anything outside the
conversation, so a goal costs no request beyond the turns themselves.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from core.session.messages import DeliveryRejected, DeliveryUncertain
from core.session.turn import TurnStatus

ROUNDS = 20
"""Turns a goal may take at most."""
IDLE = 2
"""Rounds in a row without a tool call and without a mark that end the goal."""

GOAL_DONE, GOAL_BLOCKED = "GOAL: DONE", "GOAL: BLOCKED"
"""The last line of a message that ends a goal."""

STOP_WORDS = frozenset({"off", "stop", "clear", "cancel", "关闭", "停止", "取消", "清除"})
"""``/goal`` followed by one of these ends the goal in force instead of setting a new one."""

_MARK = re.compile(r"^[\s>*_`#-]*GOAL:\s*(DONE|BLOCKED)\b(.*)$", re.IGNORECASE)

_HOW_TO_END = f"达成了：最后一行单独写 {GOAL_DONE}。没达成：说明还差什么，接着做。没有我就做不下去（要我拍板、缺权限、坏了修不好）：最后一行单独写 {GOAL_BLOCKED}，再写原因。"


def opening(text: str) -> str:
    """The first message of a goal: the goal, then how the model ends it."""
    return f"{text.strip()}\n\n（这是一个目标，请一直做到完成。做完后先对照目标检查结果，再按下面说的结束。{_HOW_TO_END}）"


@dataclass(slots=True)
class Goal:
    text: str
    rounds: int = 0
    """Turns taken toward it."""
    idle: int = 0
    """Turns in a row that touched no tool and did not end it."""

    def to_json(self) -> dict:
        return {"text": self.text, "rounds": self.rounds, "idle": self.idle}

    @classmethod
    def from_json(cls, raw) -> Goal | None:
        if (
            not isinstance(raw, dict)
            or not isinstance(raw.get("text"), str)
            or not raw["text"].strip()
        ):
            return None
        counts = [raw.get("rounds", 0), raw.get("idle", 0)]
        if any(isinstance(n, bool) or not isinstance(n, int) or n < 0 for n in counts):
            return None
        return cls(raw["text"], *counts)

    def next_message(self) -> str:
        """The message of the next turn: the goal again, to be checked against the result so far."""
        return f"继续推进目标（第 {self.rounds + 1}/{ROUNDS} 轮）：{self.text}\n对照目标检查现在的结果（需要就运行测试、读输出）。{_HOW_TO_END}"


@dataclass(frozen=True, slots=True)
class Step:
    prompt: str = ""
    """The message that starts the next turn; empty: the goal is over."""
    notice: str = ""
    """What the user is told (the end of the goal, and why)."""
    finished: bool = False


def mark_of(answer: str) -> tuple[str, str]:
    """``("done" | "blocked" | "", the rest of the line)`` for the last line of ``answer``. Only the last line counts: a
    message that merely mentions the mark (quoting its instructions) does not end the goal."""
    lines = [line for line in answer.splitlines() if line.strip()]
    found = _MARK.match(lines[-1]) if lines else None
    if found is None:
        return "", ""
    return found.group(1).lower(), found.group(2).strip(" \t*_`.。:：-")


def step(goal: Goal, answer: str, worked: bool) -> Step:
    """What follows a turn of the goal. ``answer``: the model's last message of the turn; ``worked``: it called a tool."""
    goal.rounds += 1
    mark, rest = mark_of(answer)
    if mark == "done":
        return Step(notice=f"目标完成了（用了 {goal.rounds} 轮）。", finished=True)
    if mark == "blocked":
        return Step(notice="目标先停下了，模型需要你：" + (rest or "见上一条回复。"))
    goal.idle = 0 if worked else goal.idle + 1
    if goal.idle >= IDLE:
        return Step(
            notice=f"模型连续 {IDLE} 轮没有动手，也没有说目标完成，目标先停在这里。可以回复它，或重新发 /goal。"
        )
    if goal.rounds >= ROUNDS:
        return Step(
            notice=f"已经做了 {ROUNDS} 轮，目标还没有完成，先停在这里。看看进展；需要的话再发一次 /goal。"
        )
    return Step(goal.next_message())


class GoalRefused(DeliveryRejected):
    """The requested start, continuation or checkpoint did not commit."""


class GoalCheckpoint:
    def __init__(self, record, save: Callable[[], bool]) -> None:
        self._record, self._save = record, save

    @property
    def raw(self) -> dict:
        return dict(self._record.goal) if self._record is not None else {}

    def write(self, data: dict) -> None:
        if self._record is None:
            return  # Native handles without goal storage keep it in memory for this open session.
        previous, self._record.goal = self._record.goal, dict(data)
        try:
            if not self._save():
                raise GoalRefused("会话保存失败，请先检查存储空间和权限。")
        except BaseException as error:
            self._record.goal = previous
            if isinstance(error, OSError):
                raise GoalRefused("会话保存失败，请先检查存储空间和权限。") from error
            raise


class GoalRun:
    """Only explicit starts activate a goal. Reading its checkpoint never schedules a turn."""

    def __init__(self) -> None:
        self.active: Goal | None = None
        self._starting: object | None = None
        self._counted: tuple[Goal, object] | None = None

    @contextmanager
    def preparing(self) -> Iterator[Callable[[], bool]]:
        if self._starting is not None:
            raise GoalRefused("目标正在准备，未重复启动。")
        request = self._starting = object()
        try:
            yield lambda: self._starting is request
        finally:
            if self._starting is request:
                self._starting = None

    def clear(self, store: GoalCheckpoint) -> bool:
        had_goal = self._starting is not None or self.active is not None or bool(store.raw)
        self._starting = self.active = self._counted = None
        if had_goal and store.raw:
            store.write({})
        return had_goal

    def detach(self, goal: Goal) -> None:
        """A lost binding cannot continue its goal or update another binding's saved checkpoint."""
        if self.active is goal:
            self.active = self._counted = None

    def pause(self, store: GoalCheckpoint, *, finished: bool = False) -> None:
        goal, self.active = self.active, None
        self._counted = None
        store.write(goal.to_json() if goal and not finished else {})

    @staticmethod
    def requested(text: str, store: GoalCheckpoint) -> Goal:
        if text.lower() != "resume":
            return Goal(text)
        data = store.raw
        if data.get("deliveryUncertain"):
            raise GoalRefused("上一轮投递状态不明；请核对记录，再明确设置新目标。")
        if (goal := Goal.from_json(data)) is None:
            raise GoalRefused("没有已保存的目标可以恢复：用 /goal 目标 设置一个新目标。")
        if goal.rounds >= ROUNDS:
            raise GoalRefused("已保存目标已用完轮数：检查结果后，用 /goal 目标 明确开始新一批。")
        return goal

    def dispatch(self, goal: Goal, store: GoalCheckpoint, send: Callable[[], bool]) -> bool:
        """Save before calling the sender. Only a definite refusal can restore the prior checkpoint."""
        previous, was_active = store.raw, self.active
        store.write({**goal.to_json(), "deliveryUncertain": True})
        self.active = goal
        try:
            accepted = send()
        except DeliveryRejected:
            self.active = was_active
            store.write(previous)
            raise
        except (Exception, asyncio.CancelledError) as error:
            self.active = None
            raise DeliveryUncertain("目标消息投递状态不明，请先核对记录；未自动重发。") from error
        if not accepted:
            self.active = was_active
            store.write(previous)
        else:
            try:
                store.write(goal.to_json())
            except Exception as error:
                self.active = None
                raise DeliveryUncertain(
                    "目标消息已提交，但回执保存失败；请核对记录，不要重发。"
                ) from error
        return accepted

    def after_turn(self, controller, *, require_receipt: bool) -> Step:
        goal = self.active
        if goal is None:
            return Step()
        turn = controller.transcript.turns[-1] if controller.transcript.turns else None
        if getattr(controller, "stop_hook_blocked", False):
            return Step(notice="目标先停下了：Stop Hook 未通过；模型回合已保留，但目标未标记完成。")
        outcome = getattr(turn, "fusion_outcome", "")
        if outcome in ("waiting_user", "unverified"):
            return Step()  # Recovery owns this turn. An engine finish is not acceptance.
        if turn is None or turn.status is not TurnStatus.DONE or outcome == "cancelled":
            why = (
                "这一轮出错了。"
                if turn is not None and turn.status is TurnStatus.FAILED
                else "这一轮被停止了。"
            )
            return Step(notice="目标先停下了：" + why)
        if self._counted and self._counted[0] is goal and self._counted[1] is turn:
            return Step()
        self._counted = goal, turn
        committed = getattr(controller, "reply_committed", None)
        if require_receipt and (committed is None or not committed(turn)):
            goal.rounds += 1
            return Step(
                notice="目标先停下了：这一轮未正常完成或未成功保存，未接受完成标记，也不会自动续跑。检查结果后可用 /goal resume 继续。"
            )
        answer = next((b.text for b in reversed(turn.blocks) if b.kind == "text" and b.text), "")
        return step(goal, answer, bool(turn.tools))
