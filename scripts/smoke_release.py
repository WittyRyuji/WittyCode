# --------------------------------------------------------------------------
# Info      :   Verify the release's packaged Python and private service frame.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Run inside the managed test environment with a disposable profile.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Package preflight; installed-window acceptance is a separate check."""

from __future__ import annotations

import argparse
import json
import os
import queue
import re
import stat
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

_MEDIA_PROBE = """
import sys
from io import BytesIO
from pathlib import Path
from PIL import Image
from pypdf import PdfWriter
from core.prompt.attachment import Attachment
from desktop.ui.service.electron_platform import ElectronPlatform
from desktop.ui.service.service import Service

folder = Path(sys.argv[1])
platform = ElectronPlatform(Service(BytesIO()))
try:
    image = BytesIO()
    Image.new('RGBA', (480, 240), (24, 42, 86, 144)).save(image, 'PNG')
    thumb = platform.thumbnail(Attachment('image', 'sample.png', data=image.getvalue(), media_type='image/png'))
    if not thumb or not thumb.uri.startswith('data:image/png;') or thumb.width != 320:
        raise RuntimeError('Packaged image thumbnail did not preserve its expected size and alpha format')
    file = folder / 'inventory.pdf'
    writer = PdfWriter()
    writer.add_blank_page(width=595, height=842)
    writer.write(file)
    if platform.pdf_pages(str(file)) != [(595, 842)]:
        raise RuntimeError('Packaged PDF preview returned an unexpected page size')
    if not platform.pdf_page(str(file), 0, 600).startswith('data:image/png;'):
        raise RuntimeError('Packaged PDF preview did not return a PNG')
finally:
    platform.close()
"""


def read_build_info(folder: Path) -> dict[str, str]:
    """Require a valid manifest beside the executable, as the packaged host does."""
    try:
        file = folder / "BUILD-INFO.json"
        entry = file.lstat()
        if not stat.S_ISREG(entry.st_mode) or entry.st_size > 4096:
            raise ValueError("not a small regular manifest")
        info = json.loads(file.read_text(encoding="utf-8"))
        branch, commit = info["branch"], info["commit"]
        if (
            not isinstance(branch, str)
            or not branch.strip()
            or len(branch) > 200
            or re.search(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\ud800-\udfff]", branch)
            or not isinstance(commit, str)
            or not re.fullmatch(r"(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})", commit)
        ):
            raise ValueError("invalid fields")
    except (OSError, ValueError, TypeError, KeyError, RecursionError) as error:
        raise RuntimeError("Missing or invalid packaged BUILD-INFO.json") from error
    return {"branch": branch, "commit": commit}


def smoke(folder: Path, profile: Path) -> None:
    """Open the bundled service, complete app.init and confirm normal EOF shutdown."""

    from desktop.ui.service.service import read_frame, write_frame

    read_build_info(folder)
    subprocess.run(
        [
            sys.executable,
            str(Path(__file__).resolve().parents[1] / "dev-tool" / "architecture" / "checks.py"),
            "--root",
            str(folder / "app"),
            "--package",
        ],
        check=True,
        timeout=120,
    )
    host = folder / "resources" / "app" / "host"
    python = folder / "python" / "python.exe"
    for expected in (
        folder / "WittyCode.exe",
        python,
        host / "entry.js",
        host / "preload.js",
        folder / "app" / "desktop" / "ui_dist" / "index.html",
    ):
        if not expected.is_file():
            raise RuntimeError(f"Missing packaged file: {expected.relative_to(folder)}")
    project = profile / "inventory"
    project.mkdir()
    frames: queue.Queue[dict[str, Any] | None] = queue.Queue()
    environment = os.environ.copy()
    for key in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP"):
        directory = profile / key.lower()
        directory.mkdir(exist_ok=True)
        environment[key] = str(directory)
    subprocess.run(
        [str(python), "-B", "-c", _MEDIA_PROBE, str(project)],
        cwd=folder,
        env=environment,
        timeout=20,
        check=True,
    )
    with (profile / "service.log").open("w+b") as error_log:
        proc = subprocess.Popen(
            [
                str(python),
                "-B",
                "-m",
                "desktop.ui.service.entry",
                "--settings",
                str(profile / "settings.json"),
                "--project",
                str(project),
            ],
            cwd=folder,
            env=environment,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=error_log,
        )
        assert proc.stdin is not None and proc.stdout is not None
        source = proc.stdout

        def drain() -> None:
            try:
                while (frame := read_frame(source)) is not None:
                    frames.put(frame)
            finally:
                frames.put(None)

        thread = threading.Thread(target=drain, daemon=True)
        thread.start()
        try:
            write_frame(proc.stdin, {"kind": "call", "id": 1, "method": "app.init", "params": {}})
            while (frame := frames.get(timeout=20)) is not None:
                if frame.get("id") == 1:
                    if not frame.get("ok") or not isinstance(frame.get("payload"), dict):
                        raise RuntimeError("Bundled Python did not initialize the desktop service")
                    break
            else:
                raise RuntimeError("Bundled Python exited before completing app.init")
            proc.stdin.close()
            if proc.wait(timeout=12):
                raise RuntimeError("Bundled Python exited unsuccessfully after EOF")
        except Exception:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=8)
            error_log.seek(0)
            print(error_log.read().decode("utf-8", errors="replace"), file=sys.stderr)
            raise
        finally:
            thread.join(timeout=3)
            proc.stdout.close()
            proc.stdin.close()


def main() -> int:
    """Run preflight in scratch owned by the current managed run."""

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="release-smoke-") as temporary:
        smoke(args.folder.resolve(), Path(temporary))
    print("Packaged Electron files, PDF/image previews, and embedded Python app.init / EOF: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
