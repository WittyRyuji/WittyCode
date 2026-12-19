# --------------------------------------------------------------------------
# Info      :   Verify event-log volumes and the index-backed reopening of a session archive.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-03
# Guide     :   Synthetic archives under tmp_path only. Volume limits are patched small so a few
#               events fill a volume; "older build" logs are made by renaming the first volume to
#               events.jsonl or by deleting index rows.
# Version   :   0.2 dev
# Changelog :   0.2 volumes numbered from events.0001.jsonl, legacy migration, index readiness
#               0.1 first
# --------------------------------------------------------------------------
"""A log fills volumes turn by turn, and reopening a session never loads a whole log."""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.session.archive import index as archive_index
from core.session.archive import manifest as archive_manifest
from core.session.archive import volumes as archive_volumes
from core.session.archive import io
from core.session.archive.binding import ArchiveBinding
from core.session.archive.manifest import ArchiveError
from core.session.archive.store import SessionArchive
from core.session.storage.meter import ArchiveMeter

NATIVE = "native-1"
CONNECTION = "conn-a"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """The synthetic archive root."""

    return tmp_path / "session"


@pytest.fixture
def small(monkeypatch: pytest.MonkeyPatch) -> None:
    """Volumes that take no new turn past 600 bytes and never grow past 4000."""

    monkeypatch.setattr(archive_volumes, "VOLUME_SEAL", 600)
    monkeypatch.setattr(archive_volumes, "VOLUME_HARD", 4000)


def _binding(archive: SessionArchive) -> ArchiveBinding:
    """A controller binding on the archive's GPT instance."""

    binding = ArchiveBinding(archive, NATIVE)
    binding.ensure_instance("gpt", NATIVE, CONNECTION)
    return binding


def _reopen(root: Path, sid: str) -> ArchiveBinding:
    """The same controller after the application restarted."""

    return ArchiveBinding(SessionArchive.open(root, sid), NATIVE)


def _turns(*starts: int) -> list[SimpleNamespace]:
    """Controller turns that begin at the given item indices."""

    return [SimpleNamespace(start=start) for start in starts]


def _items(count: int, size: int = 100) -> list[dict]:
    """Synthetic model items of roughly ``size`` characters each."""

    return [{"type": "message", "text": str(n % 10) * size} for n in range(count)]


def _lines(path: Path) -> list[dict]:
    """Every record of one volume, seal lines included."""

    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def _names(directory: Path) -> list[str]:
    """The instance's event-log volumes in order."""

    return [path.name for path in archive_volumes.files(directory)]


def _forget_rows(root: Path, where: str = "") -> None:
    """Drop live-event rows, as a build without them or a crash before their commit leaves the index."""

    with io.Index(root / io.INDEX_NAME).write() as db:
        db.execute("DELETE FROM events" + where)


def _refuse(*_args: object, **_kwargs: object) -> None:
    """Stand-in for a reader the reopening path must not use."""

    raise AssertionError("a log was read in full")


def _assert_rows_point_at_their_lines(root: Path, archive: SessionArchive) -> None:
    """Each indexed byte range holds exactly the event the row names."""

    rows = io.Index(root / io.INDEX_NAME).query(
        "SELECT file, byte_offset, byte_length, record_id FROM events WHERE sid = ?", (archive.sid,)
    )
    assert rows
    for row in rows:
        with (archive.dir / row["file"]).open("rb") as stream:
            stream.seek(row["byte_offset"])
            assert json.loads(stream.read(row["byte_length"]))["id"] == row["record_id"]


def _user_version(root: Path) -> int:
    return io.Index(root / io.INDEX_NAME).query("PRAGMA user_version")[0]["user_version"]


def test_volume_names_count_in_four_hex_digits_from_one() -> None:
    assert [archive_volumes.filename(n) for n in (1, 10, 0xFFFF)] == [
        "events.0001.jsonl",
        "events.000a.jsonl",
        "events.ffff.jsonl",
    ]
    assert archive_volumes.number_of(Path("events.jsonl")) == 0
    assert not archive_volumes.VOLUME.fullmatch("events.0000.jsonl")


def test_a_full_volume_takes_the_rest_of_its_turn_then_seals(root: Path, small: None) -> None:
    archive = SessionArchive.create(root)
    binding = _binding(archive)
    items = _items(10)
    binding.sync(items[:8], _turns(0))
    directory = archive.dir / "gpt" / binding.instance.iid
    first = directory / "events.0001.jsonl"
    assert first.stat().st_size > archive_volumes.VOLUME_SEAL and _names(directory) == [
        "events.0001.jsonl"
    ]

    binding.sync(items, _turns(0, 8))
    head, tail = _lines(first), _lines(directory / "events.0002.jsonl")
    assert head[-1] == {"sealed": True, "last": 8, "next": "events.0002.jsonl"}
    assert [record["seq"] for record in head[:-1]] == list(range(1, 9))
    assert [record["seq"] for record in tail] == [9, 10] and {
        record["turn"] for record in tail
    } == {2}
    assert [event["seq"] for event in archive.events(binding.instance)] == list(range(1, 11))
    assert archive.locate(tail[0]["id"])["file"].endswith("events.0002.jsonl")
    _assert_rows_point_at_their_lines(root, archive)


def test_an_event_past_the_hard_limit_rolls_mid_turn(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(archive_volumes, "VOLUME_SEAL", 10**9)
    monkeypatch.setattr(archive_volumes, "VOLUME_HARD", 1000)
    archive = SessionArchive.create(root)
    binding = _binding(archive)
    binding.sync(_items(6, 300), _turns(0))

    directory = archive.dir / "gpt" / binding.instance.iid
    assert _names(directory) == ["events.0001.jsonl", "events.0002.jsonl", "events.0003.jsonl"]
    assert all(path.stat().st_size <= 1000 for path in archive_volumes.files(directory))
    assert [event["seq"] for event in archive.events(binding.instance)] == list(range(1, 7))


def test_the_last_volume_number_is_never_passed(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(archive_volumes, "VOLUME_HARD", 500)
    monkeypatch.setattr(archive_volumes, "VOLUME_LAST", 2)
    archive = SessionArchive.create(root)
    instance = archive.enter("gpt", CONNECTION, NATIVE)
    for _ in range(2):
        archive.append_event(instance, {"text": "z" * 300})
    with pytest.raises(ArchiveError, match="archive[.]volume_full"):
        archive.append_event(instance, {"text": "z" * 300})


def test_reopening_answers_from_the_index_without_reading_the_log(
    root: Path, small: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = SessionArchive.create(root)
    binding = _binding(archive)
    items = _items(12)
    binding.sync(items[:6], _turns(0, 3))
    archived = list(binding._log_ids())

    monkeypatch.setattr(io, "read_lines", _refuse)
    monkeypatch.setattr(io, "iter_lines", _refuse)
    reopened = _reopen(root, archive.sid)
    reopened.sync(items, _turns(0, 3, 6, 9))
    assert reopened._log_ids()[:6] == archived and len(reopened._log_ids()) == 12


def _legacy_log(root: Path) -> tuple[SessionArchive, ArchiveBinding, Path, list[bytes]]:
    """Five turns in one unnumbered events.jsonl, as builds before volumes left a log; returns its lines too."""

    archive = SessionArchive.create(root)
    binding = _binding(archive)
    binding.sync(_items(20), _turns(0, 4, 8, 12, 16))
    directory = archive.dir / "gpt" / binding.instance.iid
    legacy = (directory / "events.0001.jsonl").replace(directory / archive_volumes.LEGACY_LOG)
    _forget_rows(root)
    return archive, binding, directory, legacy.read_bytes().splitlines(keepends=True)


def _event_lines(directory: Path) -> list[bytes]:
    """Every event line of an instance log in volume order, seal lines left out."""

    return [
        line
        for path in archive_volumes.files(directory)
        for line in path.read_bytes().splitlines(keepends=True)
        if not archive_volumes.is_seal(json.loads(line))
    ]


def _limit_volumes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Shrink volumes so the five-turn log is past the read limit: one turn then fills a volume."""

    monkeypatch.setattr(archive_volumes, "VOLUME_SEAL", 600)
    monkeypatch.setattr(archive_volumes, "VOLUME_HARD", 1500)


def _assert_migrated(directory: Path, original: list[bytes], count: int) -> None:
    """Numbered volumes only, one turn per sealed volume, every event line kept byte for byte."""

    volumes = archive_volumes.files(directory)
    assert [path.name for path in volumes] == [
        archive_volumes.filename(n) for n in range(1, count + 1)
    ]
    assert (
        not (directory / archive_volumes.LEGACY_LOG).exists()
        and not (directory / archive_volumes.REPACK).exists()
    )
    assert _event_lines(directory) == original
    for path in volumes[:-1]:
        records = _lines(path)
        assert (
            archive_volumes.is_seal(records[-1])
            and len({record["turn"] for record in records[:-1]}) == 1
        )
    assert all(path.stat().st_size <= archive_volumes.VOLUME_HARD for path in volumes)


def test_an_older_unnumbered_log_is_migrated_to_the_first_numbered_volume_on_open(
    root: Path,
) -> None:
    archive, binding, directory, original = _legacy_log(root)
    reopened = _reopen(root, archive.sid)

    _assert_migrated(directory, original, 1)
    assert reopened._log_ids() == binding._log_ids()
    _assert_rows_point_at_their_lines(root, reopened.archive)


def test_an_older_log_past_the_read_limit_is_migrated_into_volumes_on_open(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive, binding, directory, original = _legacy_log(root)
    archived = list(binding._log_ids())
    _limit_volumes(monkeypatch)
    meter = ArchiveMeter(root)
    reopened = ArchiveBinding(SessionArchive.open(root, archive.sid, meter=meter), NATIVE)

    _assert_migrated(directory, original, 5)
    assert reopened._log_ids() == archived
    assert reopened.archive.locate(archived[-1])["file"].endswith("events.0005.jsonl")
    _assert_rows_point_at_their_lines(root, reopened.archive)
    assert meter.usage()["history"] == (archive.dir / "manifest.json").stat().st_size + sum(
        path.stat().st_size for path in archive_volumes.files(directory)
    )

    monkeypatch.setattr(io, "read_lines", _refuse)
    monkeypatch.setattr(io, "iter_lines", _refuse)
    again = _reopen(root, archive.sid)
    again.sync(_items(22), _turns(0, 4, 8, 12, 16, 20))
    assert again._log_ids()[:20] == archived
    assert [record["seq"] for record in _lines(directory / "events.0006.jsonl")] == [21, 22]


def test_a_verified_migration_interrupted_mid_swap_finishes_on_the_next_open(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive, binding, directory, original = _legacy_log(root)
    _limit_volumes(monkeypatch)
    finish = archive_volumes.finish_repack
    monkeypatch.setattr(archive_volumes, "finish_repack", lambda _directory: False)
    SessionArchive.open(root, archive.sid)
    staging = directory / archive_volumes.REPACK
    assert (staging / archive_volumes.REPACK_DONE).is_file()
    assert (directory / archive_volumes.LEGACY_LOG).read_bytes().splitlines(
        keepends=True
    ) == original
    (staging / "events.0001.jsonl").replace(directory / "events.0001.jsonl")

    monkeypatch.setattr(archive_volumes, "finish_repack", finish)
    reopened = _reopen(root, archive.sid)
    _assert_migrated(directory, original, 5)
    assert reopened._log_ids() == binding._log_ids()


def test_interrupted_swap_refuses_writes_and_verifies_already_installed_bytes(root, monkeypatch):
    archive, binding, directory, original = _legacy_log(root)
    _limit_volumes(monkeypatch)
    staging = directory / archive_volumes.REPACK
    replace = os.replace

    def fail_second(source, target):
        if source == staging / "events.0002.jsonl":
            raise PermissionError("temporary swap failure")
        replace(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", fail_second)
        failed = SessionArchive.open(root, archive.sid)
    with pytest.raises(archive_manifest.ArchiveUnavailable):
        failed.append_event(binding.instance, {"text": "ambiguous"})
    marker = staging / archive_volumes.REPACK_DONE
    assert marker.exists() and not (directory / "events.0000.jsonl").exists()
    first = directory / "events.0001.jsonl"
    installed = first.read_bytes()
    first.write_bytes(
        installed.replace(b'"turn": 1', b'"turn": 9', 1)
    )  # still valid JSON and identities
    assert first.read_bytes() != installed
    damaged = SessionArchive.open(root, archive.sid)
    with pytest.raises(archive_manifest.ArchiveCorruption):
        damaged.append_event(binding.instance, {"text": "unverified"})
    assert marker.exists() and (directory / archive_volumes.LEGACY_LOG).read_bytes() == b"".join(
        original
    )
    first.write_bytes(installed)
    recovered = _reopen(root, archive.sid)
    _assert_migrated(directory, original, 5)
    recovered.sync(_items(21), _turns(0, 4, 8, 12, 16, 20))
    assert len(recovered._log_ids()) == 21


def test_an_unverified_staging_set_is_dropped_and_the_log_migrated_again(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive, binding, directory, original = _legacy_log(root)
    _limit_volumes(monkeypatch)
    (directory / archive_volumes.REPACK).mkdir()
    (directory / archive_volumes.REPACK / "events.0001.jsonl").write_bytes(b'{"partial')

    reopened = _reopen(root, archive.sid)
    _assert_migrated(directory, original, 5)
    assert reopened._log_ids() == binding._log_ids()


@pytest.mark.parametrize("marker", [b"0", b"[]", b"65536", b"not json"])
def test_invalid_verified_marker_never_prunes_a_live_volume(root, marker):
    archive = SessionArchive.create(root)
    binding = _binding(archive)
    binding.sync(_items(2), [])
    directory = archive.dir / "gpt" / binding.instance.iid
    volume = directory / "events.0001.jsonl"
    original = volume.read_bytes()
    staging = directory / archive_volumes.REPACK
    staging.mkdir()
    (staging / archive_volumes.REPACK_DONE).write_bytes(marker)
    failed = _reopen(root, archive.sid)
    with pytest.raises(archive_manifest.ArchiveCorruption):
        failed.sync(_items(3), [])
    assert (
        volume.read_bytes() == original
        and (staging / archive_volumes.REPACK_DONE).read_bytes() == marker
    )


def test_recovery_of_an_old_count_marker_also_enforces_the_actual_ceiling(root, monkeypatch):
    archive, binding, directory, original = _legacy_log(root)
    staging = directory / archive_volumes.REPACK
    staging.mkdir()
    (staging / archive_volumes.REPACK_DONE).write_bytes(b"1\n")
    (staging / "events.0001.jsonl").write_bytes(b"".join(original))
    _limit_volumes(monkeypatch)
    reopened = _reopen(root, archive.sid)
    _assert_migrated(directory, original, 5)
    assert reopened._log_ids() == binding._log_ids()


def test_a_migration_that_cannot_finish_leaves_the_log_as_it_was(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive, binding, directory, original = _legacy_log(root)
    _limit_volumes(monkeypatch)
    monkeypatch.setattr(archive_volumes, "VOLUME_LAST", 1)

    reopened = _reopen(root, archive.sid)
    assert (directory / archive_volumes.LEGACY_LOG).read_bytes().splitlines(
        keepends=True
    ) == original
    assert not (directory / archive_volumes.REPACK).exists()
    assert reopened._log_ids() == binding._log_ids()
    assert reopened.archive.events(binding.instance) == [json.loads(line) for line in original]
    with pytest.raises(ArchiveError, match="archive[.]volume_full"):
        reopened.archive.append_event(binding.instance, {"text": "must not land"})
    assert not (directory / "events.0000.jsonl").exists()
    assert not (directory / "events.0001.jsonl").exists()


def test_an_event_whose_row_was_lost_is_reindexed(root: Path) -> None:
    archive = SessionArchive.create(root)
    binding = _binding(archive)
    items = _items(4, 10)
    binding.sync(items[:3], _turns(0))
    _forget_rows(root, " WHERE seq = 3")

    reopened = _reopen(root, archive.sid)
    reopened.sync(items, _turns(0))
    assert reopened._log_ids()[:3] == binding._log_ids() and len(reopened._log_ids()) == 4


def test_a_missing_volume_is_refused(root: Path) -> None:
    archive = SessionArchive.create(root)
    instance = archive.enter("gpt", CONNECTION, NATIVE)
    archive.append_event(instance, {"text": "first"})
    (archive.dir / "gpt" / instance.iid / "events.0003.jsonl").write_text("{}\n", encoding="utf-8")
    with pytest.raises(ArchiveError, match="archive[.]volume_missing"):
        SessionArchive.open(root, archive.sid).append_event(instance, {"text": "second"})


@pytest.mark.parametrize(
    ("indices", "message"), [((0, 0), "archive.ambiguous"), ((0, 2), "archive.gap")]
)
def test_a_controller_log_must_hold_each_item_once(
    root: Path, indices: tuple[int, int], message: str
) -> None:
    archive = SessionArchive.create(root)
    instance = archive.enter("gpt", CONNECTION, NATIVE)
    for index in indices:
        archive.append_event(instance, {"source": NATIVE, "index": index, "item": {}})
    with pytest.raises(ArchiveError) as failure:
        _reopen(root, archive.sid)._log_ids()
    assert failure.value.reason == message and failure.value.code == 422


def test_rebuilding_the_index_covers_every_volume(root: Path, small: None) -> None:
    archive = SessionArchive.create(root)
    binding = _binding(archive)
    binding.sync(_items(10), _turns(0, 8))
    archived = list(binding._log_ids())
    _forget_rows(root)
    with io.Index(root / io.INDEX_NAME).write() as db:
        db.execute("DELETE FROM locations")

    assert archive_index.rebuild_index(root) == 1
    assert archive.source_events(NATIVE) == list(enumerate(archived))
    assert archive.locate(archived[-1])["file"].endswith("events.0002.jsonl")
    _assert_rows_point_at_their_lines(root, archive)


def test_the_index_is_marked_ready_and_rebuilt_when_another_build_left_it_unready(
    root: Path, small: None
) -> None:
    archive = SessionArchive.create(root)
    binding = _binding(archive)
    binding.sync(_items(10), _turns(0, 8))
    archived = list(binding._log_ids())
    assert _user_version(root) == 1
    with io.Index(root / io.INDEX_NAME).write() as db:
        for table in ("identities", "locations", "events"):
            db.execute(f"DELETE FROM {table}")
        db.execute("PRAGMA user_version = 0")

    assert archive_index.resolve_local(root, CONNECTION, NATIVE) == {
        "sid": archive.sid,
        "backend": "gpt",
        "iid": binding.instance.iid,
    }
    assert _user_version(root) == 1
    assert archive.source_events(NATIVE) == list(enumerate(archived))
    assert archive.locate(archived[-1])["file"].endswith("events.0002.jsonl")
    _assert_rows_point_at_their_lines(root, archive)


def test_one_unreadable_session_does_not_blind_the_index_rebuild(root: Path) -> None:
    good, bad = SessionArchive.create(root), SessionArchive.create(root)
    _binding(good).sync(_items(2), _turns(0))
    broken = bad.enter("gpt", "conn-b", "native-2")
    bad.append_event(broken, {"text": "kept"})
    with (bad.dir / "gpt" / broken.iid / "events.0001.jsonl").open("ab") as stream:
        stream.write(b"not json\n")
    with io.Index(root / io.INDEX_NAME).write() as db:
        for table in ("identities", "locations", "events"):
            db.execute(f"DELETE FROM {table}")
        db.execute("PRAGMA user_version = 0")

    assert archive_index.resolve_local(root, CONNECTION, NATIVE)["sid"] == good.sid
    assert archive_index.resolve_local(root, "conn-b", "native-2")["sid"] == bad.sid
    assert _user_version(root) == 1


def test_a_metered_roll_credits_every_volume(root: Path, small: None) -> None:
    meter = ArchiveMeter(root)
    archive = SessionArchive.create(root, meter=meter)
    binding = _binding(archive)
    items = _items(10)
    binding.sync(items[:8], _turns(0))
    binding.sync(items, _turns(0, 8))
    volumes = archive_volumes.files(archive.dir / "gpt" / binding.instance.iid)
    expected = (archive.dir / "manifest.json").stat().st_size + sum(
        path.stat().st_size for path in volumes
    )

    assert len(volumes) == 2 and meter.usage()["history"] == expected
    SessionArchive.open(root, archive.sid, meter=meter)
    assert meter.usage()["history"] == expected


def test_the_tail_reader_widens_past_a_long_last_line(tmp_path: Path) -> None:
    long = b'{"b": "' + b"x" * 5000 + b'"}'
    path = tmp_path / "log.jsonl"
    path.write_bytes(b'{"a": 1}\n' + long + b"\n\n")
    assert io.last_line(path, window=64) == long
    single = tmp_path / "one.jsonl"
    single.write_bytes(b"y" * 300)
    assert io.last_line(single, window=16) == b"y" * 300


def test_lines_stream_with_their_byte_offsets(tmp_path: Path) -> None:
    path = tmp_path / "log.jsonl"
    path.write_bytes(b"first\r\n\nsecond\nthird")
    assert list(io.iter_lines(path)) == [(0, b"first"), (8, b"second"), (15, b"third")]
    with pytest.raises(io.ArchiveIOError, match="archive[.]too_large"):
        list(io.iter_lines(path, line_limit=4))


def test_opening_a_session_marks_an_unmarked_index_without_a_lookup(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = SessionArchive.create(root)
    _binding(archive).sync(_items(2), _turns(0))
    assert _user_version(root) == 1
    with io.Index(root / io.INDEX_NAME).write() as db:
        db.execute("PRAGMA user_version = 0")

    def interrupted(*_args: object) -> None:
        raise OSError("interrupted index rebuild")

    with monkeypatch.context() as patch:
        patch.setattr(archive_index, "_index_events", interrupted)
        SessionArchive.open(root, archive.sid)
        assert _user_version(root) == 0, (
            "a failed rebuild stays unmarked and does not block the open"
        )
    SessionArchive.open(root, archive.sid)
    assert _user_version(root) == 1


def test_checkpoint_rolls_at_production_byte_limits(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = SessionArchive.create(root)
    binding = _binding(archive)
    directory = archive.dir / "gpt" / binding.instance.iid
    first, second = directory / "events.0001.jsonl", directory / "events.0002.jsonl"
    items, starts = [], [0]
    block = "x" * (1024 * 1024)  # reused; neither filling nor measuring loads a whole volume

    def append(text: str) -> None:
        items.append({"text": text})
        binding.sync(items, _turns(*starts))

    def fill_to(path: Path, target: int) -> None:
        while path.stat().st_size + 2 * len(block) < target:
            append(block)
        before = path.stat().st_size
        append("")
        size = path.stat().st_size
        # Account for the real envelope, even if the next seq or item index gains a digit.
        n = len(items)
        envelope = size - before + len(str(n + 1)) - len(str(n - 1))
        append("p" * (target - size - envelope))
        assert path.stat().st_size == target

    soft, hard = 32 * 1024**2 * 9 // 10, 64 * 1024**2
    append("")
    fill_to(first, soft - 1)
    starts.append(len(items))
    append("")  # a new turn starting one byte below the threshold still fits
    append("")  # crossing the threshold does not split this turn
    assert _names(directory) == [first.name] and first.stat().st_size >= soft
    starts.append(len(items))
    append("")
    assert _names(directory) == [first.name, second.name]
    seal = io.last_line(first)
    assert json.loads(seal) == {"sealed": True, "last": len(items) - 1, "next": second.name}

    # Both seals have a two-digit last seq and a four-digit successor. Reserve the
    # observed seal plus its newline, then force a hard roll without changing turns.
    fill_to(second, hard - len(seal) - 1)
    append("")
    assert second.stat().st_size == hard
    assert json.loads(io.last_line(second))["last"] == len(items) - 1
    assert _names(directory) == [first.name, second.name, "events.0003.jsonl"]
    monkeypatch.setattr(archive_index, "_manifest_names", _refuse)
    monkeypatch.setattr(io, "iter_lines", _refuse)
    assert _reopen(root, archive.sid)._log_ids() == binding._log_ids()


def test_seal_is_charged_at_the_hard_boundary(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert archive_volumes.VOLUME_SEAL == 32 * 1024**2 * 9 // 10
    assert archive_volumes.VOLUME_HARD == 64 * 1024**2
    archive = SessionArchive.create(root)
    instance = archive.enter("gpt", CONNECTION, NATIVE)
    record = {"text": "a" * 200}
    archive.append_event(instance, record)
    directory = archive.dir / "gpt" / instance.iid
    first = directory / "events.0001.jsonl"
    # Two events fit exactly, but their seal does not. The second must roll mid-turn.
    monkeypatch.setattr(archive_volumes, "VOLUME_HARD", 2 * first.stat().st_size)
    archive.append_event(instance, record)
    archive.append_event(instance, record)
    volumes = archive_volumes.files(directory)
    assert len(volumes) == 3 and all(
        path.stat().st_size <= archive_volumes.VOLUME_HARD for path in volumes
    )
    before = [path.read_bytes() for path in volumes]
    with pytest.raises(ArchiveError, match="archive[.]volume_limit"):
        archive.append_event(instance, {"text": "大" * archive_volumes.VOLUME_HARD})
    assert [path.read_bytes() for path in archive_volumes.files(directory)] == before


@pytest.mark.parametrize(
    "damage", [b"[]\n", b"not json\n", b'{"id":"other","seq":2}\n', b'{"partial"']
)
def test_bad_records_gate_only_the_damaged_instance(root: Path, damage: bytes) -> None:
    first = SessionArchive.create(root)
    instance = first.enter("gpt", CONNECTION, NATIVE)
    first.append_event(instance, {"text": "durable"})
    other = first.enter("gpt", "conn-b", "other")
    path = first.dir / "gpt" / instance.iid / "events.0001.jsonl"
    data = path.read_bytes() + damage
    path.write_bytes(data)
    reopened = SessionArchive.open(root, first.sid)
    with pytest.raises(archive_manifest.ArchiveCorruption):
        reopened.append_event(instance, {"text": "rejected"})
    with pytest.raises(archive_manifest.ArchiveCorruption):
        reopened.prepare_dump(instance, [])
    assert path.read_bytes() == data
    assert reopened.append_event(other, {"text": "unaffected"})["seq"] == 1


def test_transient_manifest_io_does_not_mark_the_root_index_ready(root: Path, monkeypatch) -> None:
    archive = SessionArchive.create(root)
    _binding(archive).sync(_items(2), [])
    with io.Index(root / io.INDEX_NAME).write() as db:
        db.execute("PRAGMA user_version = 0")

    def interrupted(_path):
        raise PermissionError("temporary read failure")

    with monkeypatch.context() as patch:
        patch.setattr(io, "read_json", interrupted)
        with pytest.raises(archive_manifest.ArchiveUnavailable):
            archive_index.resolve_local(root, CONNECTION, NATIVE)
        assert _user_version(root) == 0
    assert archive_index.resolve_local(root, CONNECTION, NATIVE)["sid"] == archive.sid
    assert _user_version(root) == 1


def test_stale_checkpoint_binding_cannot_repeat_a_controller_position(root: Path) -> None:
    archive = SessionArchive.create(root)
    writer = _binding(archive)
    stale = _reopen(root, archive.sid)
    stale.sync([], [])
    writer.sync(_items(1), [])
    with pytest.raises(ArchiveError, match="archive[.]ambiguous"):
        stale.sync(_items(2), [])
    assert len(archive.events(writer.instance)) == 1
    _reopen(root, archive.sid).sync(_items(2), [])
    assert [row[0] for row in archive.source_events(NATIVE)] == [0, 1]
