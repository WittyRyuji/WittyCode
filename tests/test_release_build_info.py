# --------------------------------------------------------------------------
# Info      :   Verify release provenance, archive layout and no-clobber output.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-09
# Guide     :   Run with the managed test runner; no release build is needed.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Release provenance is explicit and existing artifacts are never overwritten."""

import json
import subprocess
import sys
import zipfile

import pytest

from scripts import build_release, smoke_release

SHA = "abcdef1234" * 4
ARCHIVE_INFO = {"branch": "归档/示例", "commit": SHA}
PACKAGE = "WittyCode-1.2.3-win-x64"


def test_archive_requires_valid_explicit_provenance(tmp_path, monkeypatch):
    archive = tmp_path / "archive"
    archive.mkdir()
    (tmp_path / ".git").mkdir()
    monkeypatch.setattr(build_release, "ROOT", archive)
    with pytest.raises(SystemExit, match="source archive"):
        build_release.build_info()
    with pytest.raises(SystemExit, match="together"):
        build_release.build_info("main")
    for branch, commit in [("", SHA), ("bad\nbranch", SHA), ("main", "abcdef1")]:
        with pytest.raises(SystemExit, match="invalid"):
            build_release.build_info(branch, commit)
    assert build_release.build_info(**ARCHIVE_INFO) == ARCHIVE_INFO
    assert build_release.build_info("archive", "1" * 64)["commit"] == "1" * 64


def test_checkout_provenance_uses_root_and_ignores_git_environment(tmp_path, monkeypatch):
    monkeypatch.setattr(build_release, "ROOT", tmp_path)
    (tmp_path / ".git").mkdir()
    monkeypatch.setenv("GIT_DIR", "elsewhere")
    calls = []

    def git(args, **kwargs):
        calls.append((args, kwargs))
        return {
            "--show-toplevel": str(tmp_path) + "\n",
            "--abbrev-ref": "main\n",
            "--verify": f"{SHA}\n",
        }[args[2]]

    monkeypatch.setattr(subprocess, "check_output", git)
    assert build_release.build_info() == {"branch": "main", "commit": SHA}
    assert calls[-1][0] == ["git", "rev-parse", "--verify", "HEAD^{commit}"]
    assert all(call[1]["cwd"] == tmp_path and "GIT_DIR" not in call[1]["env"] for call in calls)
    with pytest.raises(SystemExit, match="only for source archives"):
        build_release.build_info("archive", SHA)


@pytest.fixture
def archive_output(tmp_path, monkeypatch):
    monkeypatch.setattr(build_release, "ROOT", tmp_path)
    monkeypatch.setattr(build_release, "project_version", lambda: "1.2.3")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "build_release.py",
            "--branch",
            ARCHIVE_INFO["branch"],
            "--commit",
            SHA,
            "--output-dir",
            "out/dev/example",
            "--no-smoke",
            "--no-zip",
        ],
    )
    return tmp_path / "out" / "dev" / "example"


def test_manifest_at_root_of_package_and_zip(archive_output, monkeypatch):
    # Stop before runtime downloads and compile steps; then archive the manifest as the builder would.
    def stop():
        raise RuntimeError("stop")

    monkeypatch.setattr(build_release, "runtime_distributions", stop)
    with pytest.raises(RuntimeError, match="stop"):
        build_release.main()
    folder = archive_output / PACKAGE
    assert smoke_release.read_build_info(folder) == ARCHIVE_INFO

    target = archive_output / f"{PACKAGE}.zip"
    build_release.zip_folder(folder, target)
    with zipfile.ZipFile(target) as archive:
        assert archive.namelist() == [f"{PACKAGE}/BUILD-INFO.json"]
        assert json.loads(archive.read(f"{PACKAGE}/BUILD-INFO.json")) == ARCHIVE_INFO
    with pytest.raises(SystemExit, match="already exists"):
        build_release.main()
    assert smoke_release.read_build_info(folder) == ARCHIVE_INFO


@pytest.mark.parametrize("suffix", [".zip", ".zip.sha256", ".exe", ".exe.sha256"])
def test_builder_refuses_existing_artifact_without_touching_it(archive_output, suffix):
    archive_output.mkdir(parents=True)
    artifact = archive_output / f"{PACKAGE}{suffix}"
    artifact.write_bytes(b"original")
    with pytest.raises(SystemExit, match="already exists"):
        build_release.main()
    assert artifact.read_bytes() == b"original"
    assert not (archive_output / PACKAGE).exists()


@pytest.mark.parametrize("content", [None, b"{", b"null", b"[]", b"\xff", b" " * 4097])
def test_smoke_rejects_bad_metadata_before_starting_process(tmp_path, content):
    if content is not None:
        (tmp_path / "BUILD-INFO.json").write_bytes(content)
    with pytest.raises(RuntimeError, match="BUILD-INFO"):
        smoke_release.smoke(tmp_path, tmp_path)


def test_smoke_rejects_short_commit_and_manifests_below_the_package_root(tmp_path):
    resources = tmp_path / "resources"
    resources.mkdir()
    (resources / "BUILD-INFO.json").write_text(json.dumps(ARCHIVE_INFO), encoding="utf-8")
    with pytest.raises(RuntimeError, match="BUILD-INFO"):
        smoke_release.read_build_info(tmp_path)
    (tmp_path / "BUILD-INFO.json").write_text(
        json.dumps({**ARCHIVE_INFO, "commit": SHA[:7]}), encoding="utf-8"
    )
    with pytest.raises(RuntimeError, match="BUILD-INFO"):
        smoke_release.read_build_info(tmp_path)
