# --------------------------------------------------------------------------
# Info      :   Read a raw checkpoint page in a process with no UI, provider or Fusion runtime.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Store only synthetic records under the managed temporary directory.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys


def test_raw_pages_never_need_rendering_or_start_execution(tmp_path):
    subprocess.run(
        [sys.executable, "-IB", str(Path(__file__).resolve())], cwd=tmp_path, check=True, timeout=20
    )


def exercise():
    class Isolate:
        def find_spec(self, fullname, path, target=None):
            if fullname.partition(".")[0] in {"tests", "desktop"} or fullname.startswith(
                (
                    "core.fusion",
                    "core.provider.chatgpt",
                    "core.provider.acp",
                    "core.harness.runtime",
                )
            ):
                raise AssertionError(fullname)

    sys.meta_path.insert(0, Isolate())
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from core.session.record.indexed import IndexedSessionStore
    from core.session.record.saved import SavedSession, SavedTurn

    project = str(Path.cwd())
    store = IndexedSessionStore(Path("data"))
    saved = SavedSession("sample", project)
    for i in range(8):
        saved.turns.append(SavedTurn(i, i, i + 1))
        saved.items.append({"type": "message", "role": "user", "content": str(i)})
    store.save(saved)
    page = store.read_page(saved.id, project=project)
    assert [items[0]["content"] for _, items in page.turns] == list("34567")
    older = store.read_page(saved.id, page.cursor, project=project)
    assert [items[0]["content"] for _, items in older.turns] == list("012")
    assert not store.read_page(saved.id, project=str(Path.cwd() / "other"))
    path = store._path(saved.id)
    raw = json.loads(path.read_bytes())
    raw["id"] = "different"
    path.write_text(json.dumps(raw), encoding="utf-8")
    before = path.read_bytes()
    assert store.load(saved.id) is None and not store.prepare_pages(saved.id, project)
    assert store.read_page(saved.id, page.cursor, project=project) is None
    assert before == path.read_bytes()


if __name__ == "__main__":
    exercise()
