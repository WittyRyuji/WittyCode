# --------------------------------------------------------------------------
# Info      :   Verify the shipped execution constraints and reject malformed bounds.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Use private TOML inputs; never replace the product policy file.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The core, not a user profile, defines execution bounds."""

from __future__ import annotations

from pathlib import Path

import pytest

from desktop.core.limits import CONFIG_FILE, LIMITS, ExecutionLimits, load_limits
from desktop.setting.profile import settings_from_dict


def test_settings_cannot_replace_the_shipped_execution_bounds() -> None:
    """Validate the defaults and clamp or reset invalid profile values."""

    assert load_limits(CONFIG_FILE) == ExecutionLimits(80, 2**53 - 1, 30, 3600, 5, 8192)
    invalid = settings_from_dict({"max_steps": 2**53, "reconnect_limit": 10**9})
    assert invalid.max_steps == LIMITS.default_steps
    assert invalid.reconnect_limit <= LIMITS.maximum_reconnect_attempts


@pytest.mark.parametrize("entry", ["true", "0", "9007199254740992"])
def test_malformed_execution_caps_are_rejected(tmp_path: Path, entry: str) -> None:
    """Reject booleans, nonpositive values, and lossy command-boundary integers."""

    candidate = tmp_path / "core.toml"
    candidate.write_text(
        CONFIG_FILE.read_text(encoding="utf-8").replace(
            "maximum = 9007199254740991", f"maximum = {entry}"
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError):
        load_limits(candidate)


def test_shipped_recall_cap_cannot_be_raised_above_the_contract(tmp_path: Path) -> None:
    """Even a packaged config edit must not silently expand the per-turn budget."""

    candidate = tmp_path / "core.toml"
    candidate.write_text(
        CONFIG_FILE.read_text(encoding="utf-8").replace("8192", "8193"),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="8192 tokens per user turn"):
        load_limits(candidate)
