# --------------------------------------------------------------------------
# Info      :   Launch the built Electron desktop from a source checkout.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-03
# Guide     :   The host alone owns the window and the Python service lifetime.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Source entry point: ``python -m desktop``."""

from desktop import _pyguard  # noqa: F401 (first import: Python 3.11 guard)

import argparse
import os
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

from desktop.localization.messages import message

_ROOT = Path(__file__).resolve().parent.parent


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="WittyCode", description=message("launcher.start"))
    parser.add_argument("--settings", metavar="FILE", type=Path, help=message("launcher.settings"))
    parser.add_argument(
        "--project",
        metavar="DIR",
        type=Path,
        action="append",
        default=[],
        help=message("launcher.project"),
    )
    parser.add_argument("--page", metavar="FILE", type=Path, help=message("launcher.page"))
    parser.add_argument("--preview", action="store_true", help=message("launcher.preview"))
    parser.add_argument("--debug", action="store_true", help=message("launcher.debug"))
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Launch the locked checkout host or report what needs to be built."""

    options = _parser().parse_args(argv)
    host = _ROOT / "desktop/ui"
    package = host / "node_modules/electron/dist"
    electron = package / "electron.exe" if sys.platform == "win32" else package / "electron"
    entry = host / "build/host/entry.js"
    page = options.page or _ROOT / "desktop/ui_dist/index.html"
    if not electron.is_file() or not entry.is_file():
        raise SystemExit(message("launcher.host"))
    if not page.is_file():
        raise SystemExit(message("launcher.missing"))
    service = Path(sys.executable)
    if service.name.lower() == "pythonw.exe":
        # The window is GUI-only, but the service must have stdin and stdout redirected by Electron.
        service = service.with_name("python.exe")
    args = [str(electron), str(entry), "--page", str(page.resolve()), "--python", str(service)]
    override = options.settings or os.environ.get("WITTYCODE_SETTINGS", "").strip()
    if override:
        settings = Path(override).expanduser().resolve()
        # Chromium needs the selected profile before the JavaScript entry starts.
        args += [f"--user-data-dir={settings.parent / 'electron'}", "--settings", str(settings)]
    for project in options.project:
        args += ["--project", str(project.resolve())]
    if options.preview:
        args.append("--preview")
    if options.debug:
        args.append("--service-debug")  # --debug is a retired Node switch; Electron exits with 9.
    return subprocess.run(args, cwd=_ROOT, check=False).returncode


if __name__ == "__main__":
    sys.exit(main())
