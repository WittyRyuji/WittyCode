# --------------------------------------------------------------------------
# Info      :   Tests of archive publish recovery.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-22
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Conditional commit at ``SessionArchive.publish`` (the ``checkpoint`` hook) and its pass-through in
``chatgpt/archive_binding``: a companion save that fails inside the commit window must leave the
previous ``latest``, the live record locations and the older committed generations untouched — the
snapshot file landed mid-fault is removed, never kept as the tip. Synthetic sessions only.
"""

from __future__ import annotations

import json
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

import pytest

from core.session.archive import manifest as archive_manifest
from core.session.archive import index as archive_index
from core.session.archive import io as archive_io
from core.session.archive import volumes as archive_volumes
from core.session.archive.binding import ArchiveBinding
from core.session.archive.store import SessionArchive
from core.session.storage.meter import ArchiveMeter


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return tmp_path / "session"


@pytest.fixture
def archive(root: Path) -> SessionArchive:
    return SessionArchive.create(root)


def bind(archive: SessionArchive, backend="gpt", connection="conn-a", native="native-1"):
    return archive.enter(backend, connection, native)


def _staged(archive: SessionArchive, instance, records, evicted):
    return archive.prepare_dump(instance, records, evicted=evicted)


def _dumps(archive: SessionArchive, instance) -> Path:
    return archive.dir / instance.backend / instance.iid / "dumps"


def fail(_entry) -> None:
    raise OSError("compat save failed")


def test_a_failed_checkpoint_restores_the_old_latest_and_locations(
    archive: SessionArchive, root: Path
):
    instance = bind(archive)
    e1 = archive.append_event(instance, {"type": "user", "text": "x"})
    prepared = _staged(archive, instance, [e1], [e1["id"]])
    with pytest.raises(OSError, match="compat save failed"):
        archive.publish(prepared, {"text": "summary"}, checkpoint=fail)

    assert archive.latest() == (None, None)
    assert archive.manifest["generations"] == [] and archive.manifest["latest"] is None
    live = archive.locate(e1["id"])
    assert live["generation"] is None and live["file"].endswith("events.0001.jsonl")
    # The file landed mid-fault is gone — not kept as the tip, not left blocking a retry.
    assert not list(_dumps(archive, instance).glob("g*.jsonl.gz"))
    reopened = SessionArchive.open(root, archive.sid)
    assert reopened.latest() == (None, None)
    # The same generation number stages and commits cleanly afterwards.
    retry = _staged(archive, instance, [e1], [e1["id"]])
    entry = archive.publish(retry, {"text": "summary"})
    assert entry["gen"] == 1 and archive.latest() == (1, None)


def test_a_successful_checkpoint_commits_normally(archive: SessionArchive):
    instance = bind(archive)
    e1 = archive.append_event(instance, {"type": "user", "text": "x"})
    prepared = _staged(archive, instance, [e1], [e1["id"]])
    seen: list[dict] = []
    entry = archive.publish(prepared, {"text": "summary"}, checkpoint=seen.append)

    assert entry["gen"] == 1
    assert seen and seen[0]["gen"] == 1 and seen[0]["file"].endswith("g000001.jsonl.gz")
    assert archive.latest() == (1, None)
    assert archive.locate(e1["id"])["generation"] == 1


def test_a_failed_checkpoint_keeps_earlier_generations_and_live_rows(archive: SessionArchive):
    instance = bind(archive)
    e1 = archive.append_event(instance, {"type": "user", "text": "committed"})
    archive.publish(_staged(archive, instance, [e1], [e1["id"]]), {"text": "gen-1"})
    e2 = archive.append_event(instance, {"type": "assistant", "text": "newer"})

    with pytest.raises(RuntimeError, match="save blew up"):
        archive.publish(
            _staged(archive, instance, [e1, e2], [e2["id"]]),
            {"text": "gen-2"},
            checkpoint=lambda _entry: (_ for _ in ()).throw(RuntimeError("save blew up")),
        )

    assert archive.latest() == (1, None)
    assert archive.read_generation(1)["header"]["generation"] == 1
    # Generation 1's ownership is untouched; only the failed commit's own writes went back.
    assert archive.locate(e1["id"])["generation"] == 1
    live = archive.locate(e2["id"])
    assert live["generation"] is None and live["file"].endswith("events.0001.jsonl")
    assert not (_dumps(archive, instance) / "g000002.jsonl.gz").exists()


def test_a_failed_checkpoint_with_meter_returns_the_commit_bytes(root: Path):
    meter = ArchiveMeter(root)
    archive = SessionArchive.create(root, meter=meter)
    instance = bind(archive)
    e1 = archive.append_event(instance, {"type": "user", "text": "x"})
    before = meter.usage()

    with pytest.raises(OSError, match="compat save failed"):
        archive.publish(
            _staged(archive, instance, [e1], [e1["id"]]), {"text": "summary"}, checkpoint=fail
        )

    after = meter.usage()
    assert archive.latest() == (None, None)
    assert after["dump"] == before["dump"] == 0
    assert after["history"] == before["history"]
    assert not list(_dumps(archive, instance).glob("g*.jsonl.gz"))


def test_binding_publish_passes_the_checkpoint_through(archive: SessionArchive, root: Path):
    binding = ArchiveBinding(archive, "native-1")
    binding.ensure_instance("gpt", "native-1", "conn-a")
    items = [
        {"type": "user", "text": "a"},
        {"type": "assistant", "text": "b"},
        {"type": "user", "text": "c"},
    ]
    binding.sync(items, [])
    history = [{"kind": "summary", "text": "digest"}, *items]
    pending = binding.prepare(history, 0, 1)
    entry = {
        "upto": 2,
        "summary": "digest",
        "kept": "",
        "at": 0.0,
        "before": 9,
        "after": 3,
        "model": "synthetic",
        "mechanical": False,
    }

    with pytest.raises(OSError, match="compat save failed"):
        binding.publish(pending, entry, checkpoint=fail)
    assert archive_manifest.latest_generation(root, archive.sid) == (None, None)

    binding.publish(binding.prepare(history, 0, 1), entry)
    assert archive_manifest.latest_generation(root, archive.sid) == (1, None)


@pytest.mark.parametrize("side", ["before", "after"])
def test_process_loss_at_repack_commit_replays_only_this_instance(root, archive, side, monkeypatch):
    instance = bind(archive)
    binding = ArchiveBinding(archive, instance.native_id)
    items = [{"text": "x" * 120, "n": i} for i in range(9)]
    binding.sync(items, [])
    events = archive.events(instance)
    owned = events[0]["id"]
    archive.publish(_staged(archive, instance, events, [owned]), {"text": "retained"})
    dump_location = archive.locate(owned)
    directory = archive.dir / instance.backend / instance.iid
    other = SessionArchive.create(root)
    peer = bind(other, connection="separate", native="other")
    peer_event = other.append_event(peer, {"text": "intact"})

    # Oversized *numbered* source and complete, equal-count index. Neither row count
    # nor the disappearance of events.jsonl can detect a crash after the file swap.
    script = """
import os, sys
from contextlib import contextmanager
from pathlib import Path
from core.session.archive import store as a, io as archive_io, volumes as archive_volumes
root, sid, iid, side = sys.argv[1:]
archive_volumes.VOLUME_HARD = 700
marker = Path(root, sid, "gpt", iid, archive_volumes.REPACK, archive_volumes.REPACK_DONE)
write = archive_io.Index.write
@contextmanager
def interrupted(index):
    with write(index) as db:
        yield db
        if marker.is_file() and side == "before":
            os._exit(73)
    if marker.is_file() and side == "after":
        os._exit(73)
archive_io.Index.write = interrupted
a.SessionArchive.open(root, sid)
"""
    result = subprocess.run(
        [sys.executable, "-c", script, str(root), archive.sid, instance.iid, side],
        cwd=Path(__file__).resolve().parents[1],
        timeout=30,
    )
    assert (
        result.returncode == 73
        and (directory / archive_volumes.REPACK / archive_volumes.REPACK_DONE).is_file()
    )
    assert other.locate(peer_event["id"])["pos"] == 1
    assert other.append_event(peer, {"text": "still writable"})["seq"] == 2
    assert archive.locate(events[-1]["id"])["file"].endswith("0001.jsonl") == (side == "before")
    with pytest.raises(archive_manifest.ArchiveUnavailable):
        binding.sync(items + [{"text": "wait for recovery"}], [])

    monkeypatch.setattr(archive_volumes, "VOLUME_HARD", 700)

    def no_rebuild(*_args):
        pytest.fail("recovery must not scan sibling manifests")

    monkeypatch.setattr(archive_index, "_manifest_names", no_rebuild)
    recovered = SessionArchive.open(root, archive.sid)
    assert not (directory / archive_volumes.REPACK).exists()
    assert recovered.events(instance) == events
    assert recovered.read_generation(1)["records"] == events
    assert recovered.locate(owned) == dump_location
    rows = archive_io.Index(root / archive_io.INDEX_NAME).query(
        "SELECT * FROM events WHERE sid = ? ORDER BY seq", (archive.sid,)
    )
    assert len(rows) == len(events) and len({row["file"] for row in rows}) > 1
    for row, event in zip(rows, events, strict=True):
        assert row["record_id"] == event["id"] and row["item_index"] == event["index"]
        with (recovered.dir / row["file"]).open("rb") as stream:
            stream.seek(row["byte_offset"])
            assert json.loads(stream.read(row["byte_length"])) == event
        if event["id"] != owned:
            assert recovered.locate(event["id"]) == {
                "generation": None,
                "backend": instance.backend,
                "iid": instance.iid,
                "file": row["file"],
                "pos": event["seq"],
            }
    ArchiveBinding(recovered, instance.native_id).sync(items + [{"text": "continued"}], [])
    assert recovered.events(instance)[-1]["seq"] == len(events) + 1


@pytest.mark.parametrize("side", ["before", "after"])
def test_metered_checkpoint_commit_error_gates_retry_until_reopen(root, side, monkeypatch):
    meter = ArchiveMeter(root)
    archive = SessionArchive.create(root, meter=meter)
    instance = bind(archive)
    binding = ArchiveBinding(archive, instance.native_id)
    items = [{"text": "first"}, {"text": "second"}, {"text": "third"}]
    binding.sync(items[:1], [])
    txn = meter.txn

    @contextmanager
    def interrupted():
        with txn() as tx:
            yield tx
            if side == "before":
                raise OSError("commit interrupted")
        raise OSError("commit acknowledgement lost")

    with monkeypatch.context() as patch:
        patch.setattr(meter, "txn", interrupted)
        with pytest.raises(archive_manifest.ArchiveUnavailable):
            binding.sync(items[:2], [])
    with pytest.raises(archive_manifest.ArchiveUnavailable):
        binding.sync(items, [])
    assert len(archive.events(instance)) == 2
    recovered = SessionArchive.open(root, archive.sid, meter=meter)
    ArchiveBinding(recovered, instance.native_id).sync(items, [])
    assert [event["item"] for event in recovered.events(instance)] == items
    for seq in (1, 2, 3):
        assert recovered.locate(f"e-{instance.iid}-{seq:06d}")["pos"] == seq
