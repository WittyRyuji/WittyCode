# --------------------------------------------------------------------------
# Info      :   Expose the build version without importing a desktop host.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Use the same build value in protocol identification and app metadata.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Version shared by the core protocol and the desktop package."""

from __future__ import annotations

__version__ = "0.4.0"
CODENAME = "Backbone"
"""The release name shown with the version (Settings > 关于)."""
