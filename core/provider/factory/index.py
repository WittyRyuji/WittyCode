# --------------------------------------------------------------------------
# Info      :   Read and publish the local index of native Factory sessions without starting a CLI.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Keep the existing index format and expose a new snapshot only after replacement succeeds.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path

from core.provider.acp.errors import ACPError
from core.session.archive.io import atomic_write_text
from workspace.project import normalize_folder, same_folder


@dataclass(frozen=True)
class SavedFactorySession:
    id: str
    title: str
    model: str
    modified_at: datetime
    created_at: datetime
    message_count: None = None


def _same_project(raw: Mapping, project: str) -> bool:
    path = raw.get("project")
    try:
        return isinstance(path, str) and bool(path) and same_folder(path, project)
    except (ValueError, RuntimeError, OSError):
        return False


class FactoryIndex:
    def __init__(self, root: Path) -> None:
        self.path = root / "index.json"
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = {}
        self._rows = (
            {k: v for k, v in raw.items() if isinstance(v, dict)} if isinstance(raw, dict) else {}
        )

    def get(self, project, native):
        row = self._rows.get(native)
        if row is not None and not _same_project(row, normalize_folder(project)):
            raise ACPError("acp.session.project", backend="factory", sent="no")
        return row

    def save(self, native: str, row: Mapping) -> None:
        rows = {**self._rows, native: dict(row)}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(self.path, json.dumps(rows, ensure_ascii=False))
        self._rows = rows

    def list(self, project, limit):
        root = normalize_folder(project)
        rows = []
        for native, raw in self._rows.items():
            if not _same_project(raw, root):
                continue
            try:
                modified = datetime.fromtimestamp(raw.get("modified", 0), timezone.utc)
                created = datetime.fromtimestamp(raw.get("created", 0), timezone.utc)
            except (TypeError, ValueError, OSError, OverflowError):
                continue
            rows.append(
                SavedFactorySession(
                    native, raw.get("title", ""), raw.get("model", ""), modified, created
                )
            )
        rows.sort(key=lambda row: row.modified_at, reverse=True)
        return rows if limit is None else rows[: max(0, limit)]
