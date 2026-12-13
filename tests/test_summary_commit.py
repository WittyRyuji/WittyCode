# --------------------------------------------------------------------------
# Info      :   A summary is provisional until its session and archive commit together.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Publish synthetic candidates directly; no provider or desktop is needed.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.harness import compact
from core.prompt.input import user_message
from core.harness.errors import WittyHarnessError
from core.session.record.saved import SavedSession
from core.session.summary.commit import SummaryCommit


def setup_transaction():
    saved = SavedSession(
        "demo", "project", items=[user_message("original question")], context_used=40
    )
    history = list(saved.items)
    binding, writer = Mock(), Mock()
    mirror = SimpleNamespace(
        binding=binding, broken=False, require_synced=lambda: binding, provisional=lambda: False
    )
    commit = SummaryCommit(saved, history, mirror=mirror, writer=writer, current=lambda: True)
    view = compact.view_of(saved.items, {"summary": "summary", "upto": 1})
    candidate = compact.Compacted(view, 1, "summary", 40, 12, False)

    def publish():
        return commit.publish(
            candidate, model="demo", for_switch=True, fixed=0, target=1000, continuity=""
        )

    return saved, history, mirror, binding, writer, commit, publish


@pytest.mark.parametrize("stale", ["archive", "superseded", "closed"])
def test_stale_summary_releases_original_staging_and_cannot_publish(stale):
    saved, history, mirror, binding, writer, commit, publish = setup_transaction()
    if stale == "archive":
        writer.flush.side_effect = lambda: setattr(mirror, "binding", Mock())
    elif stale == "superseded":
        saved.compaction = {"upto": 1, "summary": "newer"}
    else:
        commit.close()
    previous = saved.compaction
    assert not publish()
    commit.close()
    assert history == saved.items and saved.context_used == 40 and saved.compaction is previous
    binding.abort.assert_called_once_with(binding.prepare.return_value)
    binding.publish.assert_not_called()
    writer.now.assert_not_called()


@pytest.mark.parametrize("disk_failure", [True, False])
def test_flush_precedes_archive_lock_and_only_a_saved_result_changes_the_live_view(disk_failure):
    saved, history, _, binding, writer, commit, publish = setup_transaction()
    previous = saved.compaction
    events = []
    writer.flush.side_effect = lambda: events.append("flush")

    def save(**options):
        assert options == {"required": True, "already_synced": True}
        events.append("checkpoint")
        if disk_failure:
            raise OSError("synthetic write failure")
        return True

    writer.now.side_effect = save

    def archive(_pending, entry, *, checkpoint):
        assert saved.compaction is entry
        events.append("archive")
        checkpoint(1)

    binding.publish.side_effect = archive
    if disk_failure:
        with pytest.raises(WittyHarnessError, match="harness.archive.commit"):
            publish()
        assert history == saved.items and saved.compaction is previous and saved.context_used == 40
    else:
        assert publish()
        assert (
            history != saved.items
            and saved.compaction["summary"] == "summary"
            and saved.context_used == 0
        )
    commit.close()
    assert not publish()
    assert binding.abort.call_count == int(disk_failure)
    assert events == ["flush", "archive", "checkpoint"]
