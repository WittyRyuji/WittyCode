# --------------------------------------------------------------------------
# Info      :   Apply documented context limits and explain overflows without dispatching a request.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Keep summary generation separate from the saved history commit.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Apply documented context limits and explain overflows without dispatching a request."""

from __future__ import annotations

from core.harness.errors import WittyHarnessError
from core.session.meter.context import format_tokens
from core.harness import compact

MANUAL_WINDOW = 128_000
"""The window a compaction the user asked for is measured against when the model's is not known."""


def summary_effort(info) -> str | None:
    """The lowest reasoning level of the model: a summary needs no deep thought, and the user's own level may be Max."""
    efforts = tuple(getattr(info, "efforts", ()) or ())
    return "low" if "low" in efforts else (efforts[0] if efforts else None)


def compaction_notice(
    name,
    economic,
    result: compact.Compacted,
    window: int | None,
    overflow: bool,
    manual: bool = False,
    *,
    present,
) -> str:
    before, after = format_tokens(result.before), format_tokens(result.after)
    if manual:
        return present("session.compact.manual", before=before, after=after)
    if overflow:
        text = present("session.compact.overflow", name=name, before=before, after=after)
    elif window and economic != window:
        text = present("session.compact.economic", name=name, before=before, after=after)
    elif window:
        text = present(
            "session.compact.window",
            name=name,
            window=format_tokens(window),
            before=before,
            after=after,
        )
    else:
        text = present("session.compact.reduced", before=before, after=after)
    if len(result.view) == 1:
        text = present(
            "session.compact.kept" if result.kept else "session.compact.all", summary=text
        )
    else:
        text = present("session.compact.earlier", summary=text)
    return present("session.compact.mechanical", summary=text) if result.mechanical else text


def too_big(
    name,
    window: int | None,
    result: compact.Compacted | None,
    estimate: int,
    fixed: int,
    overflow: bool,
) -> WittyHarnessError:
    """Why the turn ends: even compacted, its next request would not fit (the log keeps everything)."""
    need = result.after + fixed if result is not None else estimate
    return WittyHarnessError(
        "harness.context.refused" if overflow else "harness.context.full",
        sent="no",
        params={
            "model": name,
            "need": format_tokens(need),
            "window": format_tokens(window) if window else "—",
        },
    )
