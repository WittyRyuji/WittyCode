# --------------------------------------------------------------------------
# Info      :   Validate a resumable work-order boundary against its private archive.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-06
# Guide     :   Only an authoritative, saved step stop is safe to resume; never infer delivery.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from collections.abc import Mapping
from hashlib import sha256

from core.provider.sources import GUARDED, native_model
from core.fusion.task.job_store import encode
from workspace.project import same_folder


def boundary(saved):
    """Fingerprint the latest finished, step-limited session turn and its retained input/output."""

    if not saved.turns:
        return None
    last = saved.turns[-1]
    if last.status != "limit" or last.finished is None or not 0 <= last.start < len(saved.items):
        return None
    return sha256(
        encode([last.at, last.finished, last.start, saved.items[last.start :]]).encode()
    ).hexdigest()


def matches(parent, expert, saved, checkpoint) -> bool:
    return bool(
        saved is not None
        and saved.id == expert.session_id == checkpoint.get("session")
        and saved.origin.get("app") == "fusion"
        and saved.origin.get("parent") == parent.session_id
        and saved.origin.get("expert") == expert.id
        and saved.model == native_model(expert.model)
        and saved.project
        and same_folder(saved.project, parent.project)
        and (fingerprint := boundary(saved)) is not None
        and fingerprint == checkpoint.get("boundary")
    )


def capture(parent, expert, child):
    """A native seat without a proven restorable checkpoint stops, rather than replaying a prompt."""

    if expert.model.startswith(GUARDED) or child.checkpoints.failed:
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
            and not row.model.startswith(GUARDED)
        ),
        None,
    )
    if expert is None:
        return False
    parent = runtime.parent
    saved = parent.manager.sessions.load(expert.session_id)
    return matches(parent, expert, saved, checkpoint)
