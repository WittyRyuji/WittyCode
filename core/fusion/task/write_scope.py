# --------------------------------------------------------------------------
# Info      :   Normalize and resolve the bounded write scopes of frozen work.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   A logical path alone cannot attest where a link resolves.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""All consumers share the same worktree-relative path checks."""

from __future__ import annotations

import ntpath
import os
from pathlib import Path
from typing import Any

from core.fusion.errors import WittyFusionError


def logical(value: Any) -> str:
    if not isinstance(value, str) or not value.strip() or any(c in value for c in "*?\0"):
        raise WittyFusionError("fusion.scope.required", sent="no")
    raw = value.strip().replace("\\", "/")
    if (
        raw.startswith("/")
        or ntpath.splitdrive(raw)[0]
        or any(part in ("", ".", "..") for part in raw.split("/"))
    ):
        raise WittyFusionError("fusion.scope.outside", sent="no")
    return os.path.normcase(raw).replace("\\", "/")


def canonical(project: Path, value: Any) -> str:
    raw = logical(value)
    target = (project / raw).resolve(strict=False)
    try:
        target.relative_to(project)
    except ValueError as error:
        raise WittyFusionError("fusion.scope.resolved_outside", sent="no") from error
    return os.path.normcase(str(target.relative_to(project))).replace("\\", "/")
