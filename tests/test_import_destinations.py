# --------------------------------------------------------------------------
# Info      :   Verify the source-only import boundary and ownership of confirmed destination writes.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Preview must not open a destination; repeated confirmation and stale undo preserve local edits.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from core.importer import Message
from tests.test_import_bridge import FakeSource, bridge, candidate, conversation


def test_source_preview_without_desktop_or_either_concrete_destination(tmp_path):
    source = tmp_path / "home/.claude/CLAUDE.md"
    source.parent.mkdir(parents=True)
    original = b"# Review\n\nKeep the tests focused.\n"
    source.write_bytes(original)
    program = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
class NoDestination:
    def find_spec(self, fullname, path, target=None):
        if fullname.split('.')[0] in {'desktop','workspace'} or fullname in {'core.memory.store','core.session.record.import_target'}:
            raise AssertionError(fullname)
sys.meta_path.insert(0,NoDestination())
from core.importer import sources
from core.importer.workflow import ImportWorkflow
class Notes:
    def existing(self): return []
root = Path(sys.argv[2])
workflow = ImportWorkflow(Notes(), None, make_sources=lambda: sources(home=root/'home', appdata=root/'apps', env={}))
items = workflow.memories({'apps':['claude']})['items']
assert len(items) == 1 and 'Keep the tests focused.' in items[0]['text']
"""
    subprocess.run(
        [
            sys.executable,
            "-IB",
            "-c",
            program,
            str(Path(__file__).resolve().parents[1]),
            str(tmp_path),
        ],
        check=True,
    )
    assert source.read_bytes() == original and not (tmp_path / "apps").exists()


def test_repeated_confirmation_keeps_local_continuation_without_reading_source_again(tmp_path):
    info = conversation("claude:original", tmp_path)
    source = FakeSource("claude", sessions=[info], messages={info.key: [Message("user", "first")]})
    workflow, _, destination = bridge(tmp_path, source)
    result = workflow.commit({"sessions": [info.key, info.key]})
    assert len(result["sessions"]) == 1
    saved = destination.load(result["sessions"][0]["id"])
    saved.title = "local continuation"
    destination.save(saved)

    def no_read(info):
        raise AssertionError("reimport must not reopen the external conversation")

    source.read = no_read
    repeated = workflow.commit({"sessions": [info.key]})
    assert not repeated["sessions"] and not repeated["projects"] and len(repeated["skipped"]) == 1
    assert destination.load(saved.id).title == "local continuation"


def test_undo_cannot_forget_unrelated_or_subsequently_edited_notes(tmp_path):
    source = FakeSource("claude", memories=[candidate("a", "Build", "Use this build command.")])
    workflow, store, _ = bridge(tmp_path, source)
    other = store.create(title="Separate", text="A different note.", scope="global", by="user")
    imported = workflow.commit({"memories": ["a"]})["notes"][0]["id"]
    store.update(imported, by="user", text="Edited locally.")
    assert workflow.undo({"ids": [other.id, imported]}) == {"forgotten": 0}
    assert store.read(other.id).active and store.read(imported).text == "Edited locally."
    assert store.read(imported).active
