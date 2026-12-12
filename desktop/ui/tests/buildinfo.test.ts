import { strict as assert } from "node:assert";
import { execFileSync } from "node:child_process";
import { mkdtempSync, mkdirSync, renameSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { formatBuildInfo, getBuildId } from "../host/buildinfo";

const sha1 = "abcdef1234".repeat(4);

test("packaged metadata is read from the package root and fails closed", () => {
  const temp = mkdtempSync(join(tmpdir(), "buildinfo-"));
  try {
    const install = join(temp, "install"), resources = join(install, "resources");
    mkdirSync(resources, { recursive: true });
    const info = JSON.stringify({ branch: "release/test", commit: sha1 });
    writeFileSync(join(install, "BUILD-INFO.json"), info);
    writeFileSync(join(resources, "BUILD-INFO.json"), JSON.stringify({ branch: "wrong", commit: sha1 }));
    assert.equal(getBuildId(true, resources, temp), "release/test · abcdef1");
    renameSync(install, join(temp, "moved"));
    const moved = join(temp, "moved"), movedResources = join(moved, "resources");
    assert.equal(getBuildId(true, movedResources, temp), "release/test · abcdef1");
    const file = join(moved, "BUILD-INFO.json");
    for (const value of ["{", "null", "[]", Buffer.from([0xff]), info.padEnd(4097)]) {
      writeFileSync(file, value);
      assert.equal(getBuildId(true, movedResources, temp), "");
    }
    rmSync(file);
    assert.equal(getBuildId(true, movedResources, temp), "");
  } finally { rmSync(temp, { recursive: true, force: true }); }
});

test("metadata requires a displayable branch and a full SHA-1 or SHA-256", () => {
  assert.equal(formatBuildInfo({ branch: "release", commit: sha1 }), "release · abcdef1");
  assert.equal(formatBuildInfo({ branch: "归档/示例", commit: "01234567".repeat(8) }), "归档/示例 · 0123456");
  for (const branch of [" ", "a\nb", "a\u2028b", "\ud800", "a".repeat(201)]) {
    assert.equal(formatBuildInfo({ branch, commit: sha1 }), "");
  }
  for (const commit of ["abcdef1", "z".repeat(40), sha1 + "\n", null]) {
    assert.equal(formatBuildInfo({ branch: "main", commit }), "");
  }
});

test("source metadata uses host checkout, not parent checkout or Git environment", () => {
  const temp = mkdtempSync(join(tmpdir(), "buildinfo-source-"));
  const env = Object.fromEntries(Object.entries(process.env).filter(([key]) => !key.toUpperCase().startsWith("GIT_")));
  const git = (cwd: string, ...args: string[]) => execFileSync("git", ["-c", "core.hooksPath=.", "-c", "commit.gpgsign=false", ...args], {
    cwd, env, encoding: "utf8", stdio: ["ignore", "pipe", "ignore"],
  }).trim();
  const old = process.env.GIT_DIR;
  try {
    git(temp, "init", "--initial-branch=unrelated");
    git(temp, "-c", "user.name=Demo", "-c", "user.email=demo@example.invalid", "commit", "--allow-empty", "-m", "test");
    const archive = join(temp, "archive"), host = join(archive, "desktop", "ui", "build", "host");
    mkdirSync(host, { recursive: true });
    assert.equal(getBuildId(false, temp, host), "");
    git(archive, "init", "--initial-branch=demo");
    git(archive, "-c", "user.name=Demo", "-c", "user.email=demo@example.invalid", "commit", "--allow-empty", "-m", "archive");
    git(archive, "config", "core.abbrev", "4");
    process.env.GIT_DIR = join(temp, ".git");
    const expected = git(archive, "rev-parse", "HEAD").slice(0, 7);
    assert.equal(getBuildId(false, temp, host), `demo · ${expected}`);
    git(archive, "checkout", "--detach", "HEAD");
    assert.equal(getBuildId(false, temp, host), `HEAD · ${expected}`);
  } finally {
    if (old === undefined) delete process.env.GIT_DIR; else process.env.GIT_DIR = old;
    rmSync(temp, { recursive: true, force: true });
  }
});
