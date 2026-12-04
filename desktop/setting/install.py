# --------------------------------------------------------------------------
# Info      :   Publish the managed profile layout during installation.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   The application runtime never seeds or upgrades profile data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Installer-only entry point for profile data and editable default experts."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from desktop.core.fusion.identity import DEFAULT_PROFESSORS
from desktop.setting.data_layout import DataPaths, migrate
from desktop.setting.profile import default_settings_path


def install_profile(root: Path) -> DataPaths:
    """Move the profile switch forward and create only missing default Markdown files."""

    paths = migrate(root)
    if paths.professors.resolve() != paths.professors.absolute():
        raise ValueError("Expert directory resolves through a link")
    for template in sorted(DEFAULT_PROFESSORS.glob("*.md")):
        destination = paths.professors / template.name
        if destination.exists() or destination.is_symlink():
            continue
        handle = tempfile.NamedTemporaryFile(
            prefix=".professor-", dir=paths.professors, delete=False
        )
        temporary = Path(handle.name)
        try:
            with handle:
                handle.write(template.read_bytes())
                handle.flush()
                os.fsync(handle.fileno())
            try:
                if os.name == "nt":
                    temporary.rename(destination)
                else:
                    os.link(temporary, destination)
            except FileExistsError:
                pass
        finally:
            temporary.unlink(missing_ok=True)
    return paths


def main() -> int:
    """Run with the installer's explicitly selected or normal profile settings path."""

    install_profile(default_settings_path().parent)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
