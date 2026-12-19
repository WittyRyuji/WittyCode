# --------------------------------------------------------------------------
# Info      :   Validate a resumable work-order boundary against its private archive.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-06
# Guide     :   Match the saved stop and original expert before resuming; never infer delivery.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from collections.abc import Mapping
from hashlib import sha256

from core.provider.sources import GUARDED, native_model
from core.fusion.task.job_store import encode
from workspace.project import same_folder


def observer_pause(saved) -> tuple[str, str] | None:
    if not saved.turns or saved.turns[-1].status != "interrupted":
        return None
    header, _, _ = saved.turns[-1].note.partition("\n")
    prefix, _, finding = header.partition(": ")
    reason, _, ref = finding.partition(" ")
    if prefix == "Observer" and reason in ("fusion.observer.repeat", "fusion.observer.stuck"):
        return reason, ref
    return None


def boundary(saved):
    """Bind an explicit stop to its archive; preserve the legacy step-limit fingerprint."""

    if not saved.turns:
        return None
    last = saved.turns[-1]
    if last.finished is None or not 0 <= last.start < len(saved.items):
        return None
    parts = [last.at, last.finished, last.start, saved.items[last.start :]]
    if pause := observer_pause(saved):
        parts.extend([pause, saved.origin.get("fusionAcp", {}).get("session")])
    elif last.status != "limit":
        return None
    elif acp := saved.origin.get("fusionAcp"):
        if (
            not isinstance(acp, dict)
            or not acp.get("session")
            or acp.get("loadSession") is not True
        ):
            return None
        parts.extend([acp["session"], acp["loadSession"], acp.get("upto")])
    return sha256(encode(parts).encode()).hexdigest()


def belongs_to(parent, expert, saved) -> bool:
    return bool(
        saved is not None
        and saved.id == expert.session_id
        and saved.origin.get("app") == "fusion"
        and saved.origin.get("parent") == parent.session_id
        and saved.origin.get("expert") == expert.id
        and saved.model == native_model(expert.model)
        and saved.project
        and same_folder(saved.project, parent.project)
    )


def matches(parent, expert, saved, checkpoint) -> bool:
    return bool(
        belongs_to(parent, expert, saved)
        and saved.id == checkpoint.get("session")
        and (
            not expert.model.startswith(GUARDED)
            or isinstance(acp := saved.origin.get("fusionAcp"), dict)
            and acp.get("session")
            and (observer_pause(saved) or acp.get("loadSession") is True)
        )
        and (fingerprint := boundary(saved)) is not None
        and fingerprint == checkpoint.get("boundary")
    )


def capture(parent, expert, child):
    """A native seat without a proven restorable checkpoint stops, rather than replaying a prompt."""

    if child.checkpoints.failed:
        return None
    checkpoint = {"session": child.session_id, "boundary": boundary(child.saved)}
    saved = parent.manager.sessions.load(child.session_id)
    return checkpoint if matches(parent, expert, saved, checkpoint) else None


def valid(runtime, result: Mapping) -> bool:
    checkpoint = result.get("checkpoint")
    if not isinstance(checkpoint, Mapping):
        return False
    expert = next(
        (
            row
            for row in runtime.registry.agents.values()
            if row.stage == "work_order"
            and row.workstream == result.get("task_id")
            and row.status != "retired"
            and row.session_id == checkpoint.get("session")
        ),
        None,
    )
    if expert is None:
        return False
    parent = runtime.parent
    saved = parent.manager.sessions.load(expert.session_id)
    return matches(parent, expert, saved, checkpoint)
