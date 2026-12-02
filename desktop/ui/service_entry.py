# --------------------------------------------------------------------------
# Info      :   Assemble the existing Python desktop service on private Electron pipes.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Start as a child of the desktop host; EOF initiates core shutdown.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Electron's Python child process; it does not start a Qt application or window."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from typing import BinaryIO

from desktop.core.app_core import error_text
from desktop.core.settings import SETTINGS_ENV, load_settings, migrate_legacy_settings
from desktop.ui.electron_platform import ElectronPlatform
from desktop.ui.engine_setup import make_core
from desktop.ui.service import Service


async def run(options: argparse.Namespace, source: BinaryIO, output: BinaryIO) -> None:
    """Run one core until the pipe closes, without restarting or replaying calls."""

    if options.settings:
        os.environ[SETTINGS_ENV] = options.settings
    else:
        migrate_legacy_settings()
    settings = load_settings()
    for folder in options.project:
        settings.add_project(folder)
    wire = Service(output)
    platform = ElectronPlatform(wire)
    core = make_core(settings, platform, emit=wire.emit)
    try:
        await wire.serve(source, core.call, error_text)
    finally:
        try:
            await core.shutdown()
        finally:
            platform.close()


def main() -> int:
    """Reserve stdout for frames, and keep diagnostics on stderr."""

    options = argparse.ArgumentParser(prog="WittyCode service")
    options.add_argument("--settings")
    options.add_argument("--project", action="append", default=[])
    args = options.parse_args()
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)
    source, output = sys.stdin.buffer, sys.stdout.buffer
    sys.stdout = sys.stderr
    asyncio.run(run(args, source, output))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
