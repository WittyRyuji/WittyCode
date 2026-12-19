# --------------------------------------------------------------------------
# Info      :   Check logical session identity without loading the desktop or any engines.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Historical aliases name one current native segment, not another conversation.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import pytest

from core.session.binding.identity import aliases, relink, resolve, row_id


def test_registered_engines_keep_the_existing_archive_row_keys():
    from core.provider.sources import MEMORY_ENGINES

    assert {row_id(engine, "saved") for engine in MEMORY_ENGINES} == {
        "dv:saved",
        "cg:saved",
        "fy:saved",
        "ag:saved",
    }


def test_reentering_a_segment_has_one_head_and_does_not_change_the_old_index():
    original = {"cg:first": "dv:second", "dv:second": "fy:third", "cg:else": "dv:other"}
    updated = relink(original, "fy:third", row_id("chatgpt", "first"))
    assert updated == {"dv:second": "cg:first", "fy:third": "cg:first", "cg:else": "dv:other"}
    assert set(aliases(updated, "cg:first")) == {"dv:second", "fy:third"}
    assert resolve(original, "cg:first") == "fy:third"
    for occupied in ("cg:else", "dv:other"):
        with pytest.raises(ValueError, match="another conversation"):
            relink(original, "fy:third", occupied)
    with pytest.raises(ValueError, match="current session"):
        relink(original, "cg:first", "dv:new")
