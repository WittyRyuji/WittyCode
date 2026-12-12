# --------------------------------------------------------------------------
# Info      :   Store the message blocks, tool activity, prompts and settled state of one turn.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   Shared by all providers; presentation does not own this state.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, ClassVar


from core.prompt.attachment import Attachment
from core.tool.diffs import FileDiff
from core.prompt.interaction import ActionView, OptionView, QuestionView
from core.tool.description import Category, TodoEntry, describe_input


class WorkingState(str, Enum):
    """What a running turn is doing (the page's labels are in ``toolinfo.working_label``)."""

    IDLE = "idle"
    THINKING = "thinking"
    STREAMING_ASSISTANT_MESSAGE = "streaming_assistant_message"
    WAITING_FOR_TOOL_CONFIRMATION = "waiting_for_tool_confirmation"
    EXECUTING_TOOL = "executing_tool"
    COMPACTING_CONVERSATION = "compacting_conversation"


HIDDEN_MESSAGE_PREFIXES = ("context-", "todo-sug", "__internal__")
PROGRESS_TAIL_CHARS = 4000
_CANCEL_MARKERS = (
    "tool execution cancelled",
    "cancelled by user",
    "batch cancelled",
    "interrupted by user",
)
_ERROR_TRANSLATIONS = {
    "Permission interaction handler failed": "审批处理出错，已按「拒绝」处理这一步。",
    "Question interaction handler failed": "提问处理出错，已按「取消」处理这个问题。",
}


class ToolStatus(str, Enum):
    PENDING = "pending"
    AWAITING_PERMISSION = "awaiting_permission"
    RUNNING = "running"
    DONE = "done"
    ERROR = "error"
    CANCELLED = "cancelled"


TERMINAL_TOOL_STATUSES = frozenset({ToolStatus.DONE, ToolStatus.ERROR, ToolStatus.CANCELLED})


class TurnStatus(str, Enum):
    RUNNING = "running"
    DONE = "done"
    INTERRUPTED = "interrupted"
    FAILED = "failed"


class PromptStatus(str, Enum):
    PENDING = "pending"
    ANSWERED = "answered"
    RESOLVED = "resolved"
    """Settled by the engine (the call ended) without an answer from us."""
    EXPIRED = "expired"
    """The turn ended, was interrupted, or the session closed while the prompt was open."""


def is_hidden_message(message_id: str | None, visibility: str | None = None) -> bool:
    if visibility == "llm_only":
        return True
    return bool(message_id) and message_id.startswith(HIDDEN_MESSAGE_PREFIXES)


def plain(value: Any) -> Any:
    """Frozen SDK JSON (mappings / tuples) to plain dicts and lists."""
    if isinstance(value, Mapping):
        return {str(key): plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(item) for item in value]
    return value


def result_text(content: Any) -> str:
    """Flatten a tool result (string, JSON list, or SDK content blocks) to display text."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, Mapping):
        if isinstance(content.get("text"), str):
            return content["text"]
        if content.get("type") == "image":
            return "[图片]"
        return str(plain(content))
    if isinstance(content, (list, tuple)):
        return "\n".join(part for part in (result_text(item) for item in content) if part)
    text = getattr(content, "text", None)
    if isinstance(text, str):
        return text
    if getattr(content, "type", None) is not None and "image" in str(getattr(content, "type")):
        return "[图片]"
    return str(content)


def result_status(text: str, is_error: bool) -> ToolStatus:
    if not is_error:
        return ToolStatus.DONE
    lowered = text.lower()
    if any(marker in lowered for marker in _CANCEL_MARKERS):
        return ToolStatus.CANCELLED
    return ToolStatus.ERROR


def friendly_error(message: str) -> str:
    return _ERROR_TRANSLATIONS.get(message.strip(), message)


# --------------------------------------------------------------------------- nodes


@dataclass(eq=False)
class ToolItem:
    id: str
    tool_use_id: str
    name: str
    category: Category
    input: dict[str, Any] = field(default_factory=dict)
    input_final: bool = False
    status: ToolStatus = ToolStatus.PENDING
    progress: str = ""
    result: str | None = None
    is_error: bool = False
    duplicate_results: int = 0
    diffs: tuple[FileDiff, ...] = ()
    diff_source: str = ""
    decision: str | None = None
    message_id: str | None = None
    started_at: float | None = None
    finished_at: float | None = None
    version: int = 0

    @property
    def terminal(self) -> bool:
        return self.status in TERMINAL_TOOL_STATUSES

    @property
    def description(self) -> str:
        return describe_input(self.name, self.input)


@dataclass(eq=False)
class ThinkingEntry:
    id: str
    message_id: str | None = None
    block_index: int | None = None
    text: str = ""
    duration: float | None = None
    complete: bool = False
    redacted: bool = False
    version: int = 0


ActivityEntry = ToolItem | ThinkingEntry


@dataclass(eq=False)
class UserBlock:
    id: str
    text: str
    message_id: str | None = None
    version: int = 0
    attachments: tuple[Attachment, ...] = ()
    handoff: tuple[int, bool] | None = None
    """(messages, truncated): this message went out with the earlier conversation's text in front of it (engine change)."""
    who: str = ""
    """Who wrote it when that is not the user (a sub-agent's task comes from the agent that started it): the page's label."""
    steer: bool = False
    """Said while the turn was running, to steer it: not the message that started the turn."""
    pending: bool = False
    """A steer the engine has not taken in yet (an engine does so after the step it is on)."""
    retractable: bool = False
    retracting: bool = False
    kind: ClassVar[str] = "user"


@dataclass(eq=False)
class TextBlockView:
    id: str
    text: str = ""
    message_id: str | None = None
    block_index: int | None = None
    streaming: bool = False
    version: int = 0
    kind: ClassVar[str] = "text"


@dataclass(frozen=True, slots=True)
class ActivityStats:
    steps: int
    counts: dict[Category, int]
    errors: int
    cancelled: int
    thinking: int
    active: ToolItem | None


def activity_stats(entries: Iterable[ActivityEntry]) -> ActivityStats:
    counts: dict[Category, int] = {}
    steps = errors = cancelled = thinking = 0
    awaiting = running = pending = None
    for entry in entries:
        if isinstance(entry, ThinkingEntry):
            thinking += 1
            continue
        steps += 1
        counts[entry.category] = counts.get(entry.category, 0) + 1
        if entry.status is ToolStatus.ERROR:
            errors += 1
        elif entry.status is ToolStatus.CANCELLED:
            cancelled += 1
        elif entry.status is ToolStatus.AWAITING_PERMISSION:
            awaiting = entry
        elif entry.status is ToolStatus.RUNNING:
            running = entry
        elif entry.status is ToolStatus.PENDING:
            pending = entry
    return ActivityStats(steps, counts, errors, cancelled, thinking, awaiting or running or pending)


@dataclass(eq=False)
class ActivityBlock:
    id: str
    entries: list[ActivityEntry] = field(default_factory=list)
    version: int = 0
    kind: ClassVar[str] = "activity"

    @property
    def tools(self) -> list[ToolItem]:
        return [entry for entry in self.entries if isinstance(entry, ToolItem)]

    def stats(self) -> ActivityStats:
        return activity_stats(self.entries)


@dataclass(eq=False)
class QABlock:
    id: str
    pairs: list[tuple[str, str]]
    cancelled: bool = False
    version: int = 0
    kind: ClassVar[str] = "qa"


@dataclass(eq=False)
class ErrorBlock:
    id: str
    message: str
    recoverable: bool = False
    resolved: bool = False
    version: int = 0
    kind: ClassVar[str] = "error"


@dataclass(eq=False)
class NoticeBlock:
    id: str
    text: str
    version: int = 0
    kind: ClassVar[str] = "notice"


@dataclass(eq=False)
class SwitchBlock:
    """The line where a conversation changed engine (the own loop <-> Devin): what carries over to the new one."""

    id: str
    from_model: str
    from_engine: str
    to_model: str
    to_engine: str
    carried: int
    total: int
    size: int
    truncated: bool
    version: int = 0
    kind: ClassVar[str] = "switch"


Block = UserBlock | TextBlockView | ActivityBlock | QABlock | ErrorBlock | NoticeBlock | SwitchBlock


@dataclass(eq=False)
class PermissionPrompt:
    id: str
    tool_use_ids: tuple[str, ...]
    actions: tuple[ActionView, ...]
    options: tuple[OptionView, ...]
    status: PromptStatus = PromptStatus.PENDING
    selected: str | None = None
    version: int = 0
    kind: ClassVar[str] = "permission"


@dataclass(eq=False)
class QuestionPrompt:
    id: str
    tool_call_id: str
    questions: tuple[QuestionView, ...]
    status: PromptStatus = PromptStatus.PENDING
    answers: tuple[str, ...] | None = None
    version: int = 0
    who: str = ""
    """The actual asker, captured when asked rather than inferred from a later model selection."""
    options_only: bool = False
    source: str = ""
    kind: ClassVar[str] = "question"


Prompt = PermissionPrompt | QuestionPrompt


@dataclass(frozen=True)
class PlanSnapshot:
    id: str
    steps: tuple[TodoEntry, ...]


@dataclass(eq=False)
class Turn:
    id: str
    blocks: list[Block] = field(default_factory=list)
    prompts: list[Prompt] = field(default_factory=list)
    status: TurnStatus = TurnStatus.RUNNING
    started_at: float | None = None
    finished_at: float | None = None
    duration: float | None = None
    usage: Any = None
    model: str | None = None
    from_history: bool = False
    working_state: str | None = None
    stopping: bool = False
    version: int = 0
    first_output_at: float | None = None
    """When the model first produced anything in this turn (text, thinking, a tool call): the wait for it is the latency."""
    blocked_seconds: float = 0.0
    """Time the turn spent waiting for something other than the model: tools at work, answers the user had to give."""
    output_tokens: int | None = None
    """What the model wrote in this turn (thinking included), when the engine said; with ``model_seconds`` it is the speed."""
    model_seconds: float | None = None
    """The turn's time without ``blocked_seconds``."""
    blocked: bool = field(default=False, repr=False)
    ticked_at: float | None = field(default=None, repr=False)
    out_base: int | None = field(default=None, repr=False)
    out_trusted: bool = field(default=False, repr=False)
    tools: dict[str, ToolItem] = field(default_factory=dict)
    texts: dict[tuple[str, int], TextBlockView] = field(default_factory=dict, repr=False)
    thinking: dict[tuple[str, int], ThinkingEntry] = field(default_factory=dict, repr=False)
    group_of: dict[str, ActivityBlock] = field(default_factory=dict, repr=False)
    plan: PlanSnapshot | None = None
    """Latest accepted plan in event order, independent of historical tool row positions; empty steps explicitly clear it."""
    fusion_opening: str = ""
    fusion_dispatches: list[str] = field(default_factory=list)
    """Fusion's opening and confirmed starts are display metadata, not conversation text."""
    fusion_outcome: str = ""
    recovery_prompts: list[Prompt] = field(default_factory=list)
    """Projection of durable Fusion requests, which are not expired with a model turn."""

    @property
    def running(self) -> bool:
        return self.status is TurnStatus.RUNNING

    def result_status(self) -> tuple[int, str]:
        """Describe the settled session turn without assigning a Fusion verdict."""

        if self.status is TurnStatus.DONE:
            return 0, self.status.value
        if self.status is TurnStatus.INTERRUPTED:
            return 2, self.status.value
        return 1, self.status.value

    @property
    def user_block(self) -> UserBlock | None:
        first = self.blocks[0] if self.blocks else None
        return first if isinstance(first, UserBlock) else None

    def activity_entries(self) -> list[ActivityEntry]:
        return [
            entry
            for block in self.blocks
            if isinstance(block, ActivityBlock)
            for entry in block.entries
        ]

    def stats(self) -> ActivityStats:
        return activity_stats(self.activity_entries())

    def pending_prompts(self) -> list[Prompt]:
        return [prompt for prompt in self.prompts if prompt.status is PromptStatus.PENDING]
