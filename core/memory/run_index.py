# --------------------------------------------------------------------------
# Info      :   Remember which conversation produced a memory note.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Lazy provenance lookup; serialize lookup, updates and publication of the bounded on-disk index."""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Mapping
from pathlib import Path

from core.provider.sources import runtime_engine, stored_engine

MAX_RUNS = 600


class RunIndex:
    def __init__(self, root: Path):
        self.root = root
        self._runs: dict[str, dict[str, str]] = {}
        self._runs_dirty = False
        self._loaded = False
        self._lock = threading.Lock()
        self._writer = threading.Lock()

    def lookup(self, run: str) -> dict[str, str]:
        with self._lock:
            self._load()
            return self._runs.get(run, {}).copy()

    def _load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        try:
            raw = json.loads((self.root / "runs.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if isinstance(raw, Mapping):
            for run, entry in raw.items():
                if isinstance(run, str) and isinstance(entry, Mapping):
                    self._runs[run] = {
                        key: str(entry.get(key) or "")
                        for key in ("engine", "native", "title", "project")
                    }
                    self._runs[run]["engine"] = runtime_engine(self._runs[run]["engine"])

    def note_run(self, run: str, engine: str, native: str, title: str, project: str) -> bool:
        """Remember that ``run`` is this conversation (``True``: it is news, ``flush_runs`` has something to write)."""
        with self._lock:
            self._load()
            entry = {
                "engine": runtime_engine(engine),
                "native": native or "",
                "title": title or "",
                "project": project,
            }
            if self._runs.get(run) == entry:
                return False
            self._runs.pop(run, None)
            self._runs[run] = entry
            while len(self._runs) > MAX_RUNS:
                del self._runs[next(iter(self._runs))]
            self._runs_dirty = True
            return True

    def flush_runs(self) -> None:
        # Only disk publishers wait for one another. The UI can record a new run while a
        # previous snapshot is blocked in replace; that update remains dirty for the next flush.
        with self._writer:
            with self._lock:
                if not self._runs_dirty:
                    return
                snapshot = {
                    run: {**item, "engine": stored_engine(item["engine"])}
                    for run, item in self._runs.items()
                }
                self._runs_dirty = False
            path = self.root / "runs.json"
            try:
                self.root.mkdir(parents=True, exist_ok=True)
                temporary = path.with_name(path.name + ".tmp")
                temporary.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
                os.replace(temporary, path)
            except OSError:
                with self._lock:
                    self._runs_dirty = True
