# --------------------------------------------------------------------------
# Info      :   Check local guide links and documented work-order storage against the real schema.
# Author    :   WittyCode contributors
# Date      :   2026-12-16
# Guide     :   Only read repository guides and upgrade a disposable database.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

from core.fusion.task import job_schema
from core.fusion.task.job_store import JobStore

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"


def test_local_links_in_current_guides_resolve():
    guides = [
        ROOT / "README.md",
        ROOT / "README.zh-CN.md",
        ROOT / "CONTRIBUTING.md",
        ROOT / "ROADMAP.md",
        ROOT / "ROADMAP.zh-CN.md",
        DOCS / "project.md",
        DOCS / "development.md",
        DOCS / "knowledge.md",
        DOCS / "fusion.md",
        DOCS / "persistence-pairs.md",
        DOCS / "fusion-live-matrix.md",
        DOCS / "wittyharness-fusion-impact-assessment.md",
        DOCS / "newgate-architecture-check.md",
        DOCS / "newgate-module-contracts.md",
        DOCS / "newgate-single-model.md",
    ]
    broken = []
    for guide in guides:
        text = guide.read_text(encoding="utf-8")
        prose = re.sub(r"(?ms)^ *```[^\n]*\n.*?^ *``` *$|`[^`\n]*`", "", text)
        for href in re.findall(r"\]\(([^)\s]+)", prose):
            target = urlsplit(href)
            if target.scheme or target.netloc or not target.path:
                continue
            if not (guide.parent / unquote(target.path)).exists():
                broken.append((guide.relative_to(ROOT).as_posix(), href))
    assert not broken


def test_documented_job_tables_match_each_migration(tmp_path, monkeypatch):
    guide = (DOCS / "persistence-pairs.md").read_text(encoding="utf-8")
    rows = re.findall(r"^\|\s*(\d+)\s+([^|\n]+)\|", guide, re.MULTILINE)
    documented = {
        name: int(version) for version, names in rows for name in re.findall(r"`(\w+)`", names)
    }
    introduced = {}
    for version in range(1, job_schema.VERSION + 1):
        monkeypatch.setattr(job_schema, "VERSION", version)
        store = JobStore(tmp_path / "jobs.sqlite")
        with store.transaction() as db:
            assert db.execute("PRAGMA user_version").fetchone()[0] == version
            for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'"):
                introduced.setdefault(name, version)
    assert documented == introduced
