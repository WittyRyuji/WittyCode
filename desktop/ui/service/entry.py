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

from desktop.localization.messages import using_language
from desktop.ui.service.errors import error_payload
from desktop.assembly import make_core
from desktop.setting.backends import load_profile
from desktop.setting.profile import SETTINGS_ENV, default_settings_path
from core.error.log import ErrorLog, ErrorLogHandler
from desktop.ui.service.electron_platform import ElectronPlatform
from desktop.ui.service.service import Service


async def run(options: argparse.Namespace, source: BinaryIO, output: BinaryIO) -> None:
    """Run one core until the pipe closes, without restarting or replaying calls."""

    if options.settings:
        os.environ[SETTINGS_ENV] = options.settings
    handler = ErrorLogHandler(ErrorLog(default_settings_path().parent))
    logger = logging.getLogger()
    logger.addHandler(handler)
    try:
        settings = load_profile(options.project)
        with using_language(settings):
            wire = Service(output)
            platform = ElectronPlatform(wire)
            core = make_core(settings, platform, emit=wire.emit)
            try:
                await wire.serve(source, platform.with_media_reads(core.call), error_payload)
            finally:
                try:
                    await core.shutdown()
                finally:
                    platform.close()
    except Exception:
        logging.getLogger(__name__).exception("Desktop service failed")
        raise
    finally:
        logger.removeHandler(handler)
        handler.close()


def main() -> int:
    """Reserve stdout for frames, and keep diagnostics on stderr."""

    options = argparse.ArgumentParser(prog="WittyCode service")
    options.add_argument("--settings")
    options.add_argument("--project", action="append", default=[])
    options.add_argument("--debug", action="store_true")
    args = options.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.debug else logging.WARNING, stream=sys.stderr)
    source, output = sys.stdin.buffer, sys.stdout.buffer
    sys.stdout = sys.stderr
    asyncio.run(run(args, source, output))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
