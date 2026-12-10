# --------------------------------------------------------------------------
# Info      :   Build the Windows Electron application, Python service and installer.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   Run from the repository root with the project's Python.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Build the Windows Electron application, Python service and installer."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import tomllib
import urllib.request
import zipfile
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYTHON_VERSION = "3.11.9"
EMBED_URL = (
    f"https://www.python.org/ftp/python/{PYTHON_VERSION}/python-{PYTHON_VERSION}-embed-amd64.zip"
)
EMBED_MD5 = "6d9aa08531d48fcc261ba667e2df17c4"
"""From https://www.python.org/downloads/release/python-3119/ (the embeddable package, 64-bit)."""
RUNTIME_ROOTS = ("Pillow", "pypdf", "pypdfium2")
HOST_PYTHON = frozenset(
    {
        "__init__.py",
        "audio.py",
        "browse_session.py",
        "composer.py",
        "display_cache.py",
        "documents.py",
        "electron_platform.py",
        "expert_history.py",
        "expert_roster.py",
        "file_panel.py",
        "files.py",
        "inline_svg.py",
        "history_pages.py",
        "history_panel.py",
        "project_panel.py",
        "pictures.py",
        "platform.py",
        "service.py",
        "service_entry.py",
        "service_lifetime.py",
        "page_bootstrap.py",
        "session_events.py",
        "tab_release.py",
        "session_presentation.py",
        "session_tabs.py",
        "session_rows.py",
        "command_bridge.py",
        "page_updates.py",
        "page_wiring.py",
        "session_owners.py",
        "memory_wiring.py",
        "session_controls.py",
        "sidebar_listings.py",
        "sounds.py",
        "turn_projection.py",
        "turn_window.py",
        "turn_delta.py",
        "viewmodel.py",
        "cache.py",
        "toolinfo.py",
        "timefmt.py",
        "sidebar_order.py",
        "history_projection.py",
        "video_files.py",
        "errors.py",
        "import_panel.py",
        "memory_panel.py",
        "memory_view.py",
    }
)


def normalized(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def project_version() -> str:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"][
        "version"
    ]


def runtime_distributions() -> list[metadata.Distribution]:
    """The distributions the application needs to run: ``RUNTIME_ROOTS`` and what they require (markers evaluated here)."""
    from packaging.requirements import Requirement

    found: dict[str, metadata.Distribution] = {}
    stack = list(RUNTIME_ROOTS)
    while stack:
        name = stack.pop()
        if normalized(name) in found:
            continue
        dist = metadata.distribution(name)
        found[normalized(name)] = dist
        for line in dist.requires or []:
            requirement = Requirement(line)
            if requirement.marker is not None and not requirement.marker.evaluate({"extra": ""}):
                continue
            stack.append(requirement.name)
    return [found[key] for key in sorted(found)]


def fetch_embedded_python(cache: Path) -> Path:
    cache.mkdir(parents=True, exist_ok=True)
    target = cache / Path(EMBED_URL).name
    if not target.is_file():
        print(f"downloading {EMBED_URL}")
        with urllib.request.urlopen(EMBED_URL, timeout=120) as response:
            target.write_bytes(response.read())
    digest = hashlib.md5(target.read_bytes()).hexdigest()  # noqa: S324 (the checksum python.org publishes is an MD5)
    if digest != EMBED_MD5:
        target.unlink()
        raise SystemExit(
            f"{target.name}: MD5 {digest} is not the {EMBED_MD5} python.org publishes; removed it"
        )
    return target


def copy_packages(dists: list[metadata.Distribution], target: Path) -> None:
    count = 0
    for dist in dists:
        for entry in dist.files or []:
            parts = Path(str(entry)).parts
            posix = "/".join(parts)
            if ".." in parts or "__pycache__" in parts or posix.endswith((".pyc", ".pyi")):
                continue
            source = Path(str(dist.locate_file(entry)))
            if not source.is_file():
                continue
            destination = target / Path(*parts)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
            count += 1
    print(f"copied {count} files of {len(dists)} packages")


def copy_app(target: Path) -> None:
    if not (ROOT / "desktop" / "ui_dist" / "index.html").is_file():
        raise SystemExit("the page is not built: cd desktop/frontend; npm run build:app")
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from core.extension.connector_clients import from_environment

    try:
        clients = from_environment()
    except ValueError as error:
        raise SystemExit(str(error)) from error
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "connector-clients.json")

    def exclude(folder: str, names: list[str]) -> set[str]:
        if Path(folder) == ROOT / "desktop" / "asset":
            return set(ignore(folder, names)) | {"sound"}
        if Path(folder) == ROOT / "desktop" / "ui":
            return set(names) - HOST_PYTHON
        if Path(folder) == ROOT / "desktop":
            return set(ignore(folder, names)) | {"__main__.py", "frontend"}
        return set(ignore(folder, names))

    shutil.copytree(ROOT / "desktop/asset/sound", target.parent / "desktop/asset/sound")
    for name in ("desktop", "workspace", "core", "config"):
        shutil.copytree(ROOT / name, target / name, ignore=exclude)
    if clients:
        file = target / "core" / "extension" / "connector-clients.json"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps(clients), encoding="utf-8")


def write_path_file(python_folder: Path) -> None:
    """The embeddable Python reads ``python311._pth`` instead of looking for PYTHONPATH, the registry or site-packages."""
    (python_folder / "python311._pth").write_text(
        "python311.zip\n.\n..\\site-packages\n..\\app\n", encoding="utf-8"
    )


def precompile(python: Path, folders: list[Path]) -> None:
    """Byte code that is never compared with its source: the release is read-only in spirit, and a zip drops file times."""
    done = subprocess.run(
        [
            str(python),
            "-m",
            "compileall",
            "-q",
            "-j",
            "0",
            "--invalidation-mode",
            "unchecked-hash",
            *map(str, folders),
        ],
        capture_output=True,
        text=True,
    )
    if (
        done.returncode != 0
    ):  # (a data file with a .py name that is not Python: it then compiles at the first import that needs it, or never)
        print("compileall reported:\n" + "\n".join(done.stdout.splitlines()[-5:]))


def build_venv_python() -> Path:
    build_python = ROOT / ".venv-build" / "Scripts" / "python.exe"
    if not build_python.is_file():
        subprocess.run([sys.executable, "-m", "venv", str(ROOT / ".venv-build")], check=True)
    pinned = ROOT / "requirements-build.txt"
    wanted = next(
        line.split("==", 1)[1].strip()
        for line in pinned.read_text(encoding="utf-8").splitlines()
        if line.startswith("pyinstaller==")
    )
    found = subprocess.run(
        [str(build_python), "-m", "PyInstaller", "--version"], capture_output=True, text=True
    )
    if found.returncode != 0 or found.stdout.strip() != wanted:
        subprocess.run(
            [str(build_python), "-m", "pip", "install", "--quiet", "-r", str(pinned)], check=True
        )
    return build_python


def copy_electron(target: Path) -> None:
    """Package the pinned Electron binary and only the compiled host entry points."""

    host = ROOT / "desktop" / "ui"
    runtime = host / "node_modules" / "electron" / "dist"
    compiled = host / "build"
    if not (runtime / "electron.exe").is_file() or not (compiled / "entry.js").is_file():
        raise SystemExit(
            "Build desktop/ui with npm ci, electron/install.js and npm run build first"
        )
    shutil.copytree(
        runtime,
        target,
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns("default_app.asar", "electron.exe"),
    )
    shutil.copy2(runtime / "electron.exe", target / "WittyCode.exe")
    icon = target / "WittyCode.ico"
    shutil.copy2(ROOT / "desktop" / "asset" / "icon.ico", icon)
    app = target / "resources" / "app"
    app.mkdir(parents=True)
    (app / "package.json").write_text(
        json.dumps({"name": "WittyCode", "main": "entry.js"}), encoding="utf-8"
    )
    for path in compiled.rglob("*.js"):
        relative = path.relative_to(compiled)
        if "tests" in relative.parts:
            continue
        destination = app / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, destination)
    subprocess.run(
        [
            str(build_venv_python()),
            str(ROOT / "scripts/set_exe_icon.py"),
            str(target / "WittyCode.exe"),
            str(icon),
        ],
        check=True,
    )


SETUP_MAGIC = b"WCPKG1\0\0"
"""Footer ``u64 payload size | 32-byte version | magic`` — keep in sync with scripts/self_extract.py (its --selftest
verifies the pairing on every build, so a drift fails the build, not the user)."""


def build_setup_exe(archive: Path, work: Path, version: str) -> None:
    """Append the checked release archive to the standalone installer and verify the payload."""
    build_python = build_venv_python()
    subprocess.run(
        [
            str(build_python),
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "--onefile",
            "--noconsole",
            "--name",
            "WittyCode-Setup",
            "--icon",
            str(ROOT / "desktop" / "asset" / "icon.ico"),
            "--distpath",
            str(work / "setup"),
            "--workpath",
            str(work / "setup-build"),
            "--specpath",
            str(work),
            str(ROOT / "scripts" / "self_extract.py"),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    stub = (work / "setup" / "WittyCode-Setup.exe").read_bytes()
    payload = archive.read_bytes()
    footer = (
        struct.pack("<Q", len(payload)) + version.encode("utf-8").ljust(32, b"\0") + SETUP_MAGIC
    )
    exe = archive.with_suffix(".exe")
    with exe.open("xb") as handle:
        handle.write(stub + payload + footer)
    report = work / "selftest.txt"
    done = subprocess.run([str(exe), "--selftest", str(report)], timeout=600)
    text = report.read_text(encoding="utf-8").strip() if report.is_file() else "no report"
    if done.returncode != 0:
        raise SystemExit(f"the single-file exe failed its self-test: {text}")
    digest = hashlib.sha256(exe.read_bytes()).hexdigest()
    with (archive.parent / (exe.name + ".sha256")).open("x", encoding="ascii") as handle:
        handle.write(f"{digest} *{exe.name}\n")
    print(f"exe: {exe} ({exe.stat().st_size / 1e6:.0f} MB) — {text}\nsha256: {digest}")


def write_notices(dists: list[metadata.Distribution], target: Path, python_folder: Path) -> None:
    licenses = target / "licenses"
    licenses.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / "LICENSE", target / "LICENSE")
    shutil.copy2(ROOT / "NOTICE", target / "NOTICE")

    lines = [
        "WittyCode " + project_version() + " — third-party software in this release",
        "",
        "WittyCode itself is under the Apache License 2.0 (LICENSE, NOTICE). The folders next to it hold software of other authors,",
        "each under its own license; the license texts are in the folder licenses\\.",
        "",
        "Python "
        + PYTHON_VERSION
        + " (python\\) — PSF License (licenses\\python\\LICENSE.txt). https://www.python.org/",
        "Electron (MIT) and Chromium: see LICENSE.electron.txt and LICENSES.chromium.html.",
    ]
    packaged = licenses / "python"
    packaged.mkdir(exist_ok=True)
    if (python_folder / "LICENSE.txt").is_file():
        shutil.copy2(python_folder / "LICENSE.txt", packaged / "LICENSE.txt")
    lines += ["", "Python packages (site-packages\\):", ""]
    for dist in dists:
        meta = dist.metadata
        name, version = meta["Name"], dist.version
        expression = meta.get("License-Expression") or meta.get("License") or "see the package"
        home = next(
            (
                value.split(",", 1)[1].strip()
                for value in meta.get_all("Project-URL") or []
                if value.lower().startswith(("homepage", "source", "repository"))
            ),
            meta.get("Home-page") or "",
        )
        lines.append(f"- {name} {version} — {expression}" + (f" — {home}" if home else ""))
        kept = [entry for entry in dist.files or [] if "licenses" in Path(str(entry)).parts]
        for entry in kept:
            folder = licenses / normalized(name)
            folder.mkdir(exist_ok=True)
            shutil.copy2(Path(str(dist.locate_file(entry))), folder / Path(str(entry)).name)
    lines += [
        "",
        "The installer uses PyInstaller with its bootloader exception: https://pyinstaller.org/",
        "",
    ]
    (target / "THIRD_PARTY_NOTICES.txt").write_text("\n".join(lines), encoding="utf-8")


README = """WittyCode {version}

首次安装或升级请运行外层单文件安装包。安装后，双击 WittyCode.exe 启动 Electron；本包自带 Python 服务。
Use the single-file installer for first install or upgrade. The installed WittyCode.exe runs Electron and a bundled Python service.

* 数据放在 %APPDATA%\\WittyCode\\。安装时校验并切换专家、扩展和记忆目录；会话归档位置不变。
* 切换后旧版不支持直接读取新版新增数据，不要把启动旧版当作回滚。
* 本包没有代码签名，Windows SmartScreen 第一次可能提示“未知发布者”。
* 可选：装了 Devin 的话，它的模型会出现在引擎列表里；只用 ChatGPT 套餐或 API Provider 的话不需要任何别的程序。
* 命令行参数原样传给程序：WittyCode.exe --project D:\\code\\myproject
* 许可证：Apache-2.0（LICENSE、NOTICE）；第三方软件见 THIRD_PARTY_NOTICES.txt 和 licenses\\。
* 源码和问题反馈：见仓库主页。
"""


def zip_folder(folder: Path, target: Path) -> str:
    with zipfile.ZipFile(target, "x", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for path in sorted(folder.rglob("*")):
            archive.write(path, Path(folder.name) / path.relative_to(folder))
    digest = hashlib.sha256()
    with target.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    with (target.parent / (target.name + ".sha256")).open("x", encoding="ascii") as handle:
        handle.write(f"{digest.hexdigest()} *{target.name}\n")
    return digest.hexdigest()


def smoke(folder: Path) -> None:
    subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "smoke_release.py"), str(folder)],
        check=True,
        timeout=90,
    )


def build_info(branch: str | None = None, commit: str | None = None) -> dict[str, str]:
    """Identify the actual checkout, or require explicit provenance for an archive."""
    if (branch is None) != (commit is None):
        raise SystemExit("--branch and --commit must be supplied together")
    if branch is not None and (ROOT / ".git").exists():
        raise SystemExit("--branch and --commit are only for source archives")
    if branch is None:
        if not (ROOT / ".git").exists():
            raise SystemExit("source archive requires --branch and --commit")
        env = {
            key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")
        }

        def rev(*args: str) -> str:
            return subprocess.check_output(
                ["git", "rev-parse", *args],
                cwd=ROOT,
                env=env,
                encoding="utf-8",
                stderr=subprocess.DEVNULL,
                timeout=10,
            ).strip()

        try:
            if Path(rev("--show-toplevel")).resolve(strict=True) != ROOT.resolve():
                raise SystemExit("Git worktree does not match the release source root")
            branch, commit = rev("--abbrev-ref", "HEAD"), rev("--verify", "HEAD^{commit}")
        except (OSError, UnicodeError, subprocess.SubprocessError) as error:
            raise SystemExit("cannot determine release source revision") from error
    if (
        not branch
        or not branch.strip()
        or len(branch) > 200
        or re.search(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\ud800-\udfff]", branch)
        or not commit
        or not re.fullmatch(r"(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})", commit)
    ):
        raise SystemExit("invalid build branch or commit (expected the full Git object ID)")
    return {"branch": branch, "commit": commit}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-smoke", action="store_true")
    parser.add_argument("--no-zip", action="store_true")
    parser.add_argument("--keep-work", action="store_true")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=ROOT / "dist",
        help="parent directory for release artifacts",
    )
    parser.add_argument("--branch", help="source branch for an archive without .git")
    parser.add_argument("--commit", help="full source commit for an archive without .git")
    options = parser.parse_args()
    if sys.version_info[:2] != (3, 11):
        raise SystemExit("run this with the project's Python 3.11 (.venv)")
    version = project_version()
    name = f"WittyCode-{version}-win-x64"
    info = build_info(options.branch, options.commit)
    output_dir = options.output_dir.resolve()
    out = output_dir / name
    suffixes = (".zip", ".zip.sha256", ".exe", ".exe.sha256")
    artifacts = [out, *(out.with_name(name + suffix) for suffix in suffixes)]
    if any(os.path.lexists(path) for path in artifacts):
        raise SystemExit("release output already exists; choose a new --output-dir")
    out.mkdir(parents=True, exist_ok=False)
    (out / "BUILD-INFO.json").write_text(
        json.dumps(info, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    work = Path(tempfile.mkdtemp(prefix="wittycode-release-"))
    try:
        dists = runtime_distributions()
        print("packages: " + ", ".join(f"{d.metadata['Name']} {d.version}" for d in dists))
        embedded = fetch_embedded_python(ROOT / "build" / "cache")
        with zipfile.ZipFile(embedded) as archive:
            archive.extractall(out / "python")
        write_path_file(out / "python")
        copy_packages(dists, out / "site-packages")
        copy_app(out / "app")
        precompile(out / "python" / "python.exe", [out / "site-packages", out / "app"])
        copy_electron(out)
        write_notices(dists, out, out / "python")
        (out / "README.txt").write_text(README.format(version=version), encoding="utf-8")
        size = sum(path.stat().st_size for path in out.rglob("*") if path.is_file())
        print(f"folder: {out} ({size / 1e6:.0f} MB)")
        if not options.no_smoke:
            smoke(out)
        if not options.no_zip:
            archive = output_dir / f"{name}.zip"
            digest = zip_folder(out, archive)
            print(f"zip: {archive} ({archive.stat().st_size / 1e6:.0f} MB)\nsha256: {digest}")
            build_setup_exe(archive, work, version)
    finally:
        if not options.keep_work:
            shutil.rmtree(work, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
