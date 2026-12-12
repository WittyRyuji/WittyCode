import { execFileSync } from "node:child_process";
import { existsSync, lstatSync, readFileSync, realpathSync } from "node:fs";
import { resolve } from "node:path";

// The manifest is untrusted: only allow a displayable branch and a full Git object ID.
export function formatBuildInfo(value: unknown): string {
  if (!value || typeof value !== "object") return "";
  const { branch, commit } = value as Record<string, unknown>;
  if (typeof branch !== "string" || !branch.trim() || [...branch].length > 200 ||
      /[\x00-\x1f\x7f-\x9f\u2028\u2029\ud800-\udfff]/u.test(branch) ||
      typeof commit !== "string" || (commit.length !== 40 && commit.length !== 64) || /[^a-f0-9]/i.test(commit)) return "";
  return `${branch} · ${commit.slice(0, 7)}`;
}

export function getBuildId(packaged: boolean, resourcesPath: string, hostDir: string): string {
  if (packaged) {
    try {
      const manifest = resolve(resourcesPath, "../BUILD-INFO.json");
      const stat = lstatSync(manifest);
      if (!stat.isFile() || stat.size > 4096) return "";
      const text = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(readFileSync(manifest));
      return formatBuildInfo(JSON.parse(text));
    } catch { return ""; }
  }
  const root = resolve(hostDir, "../../../..");
  // A source archive within another checkout must not claim the parent's revision.
  if (!existsSync(resolve(root, ".git"))) return "";
  const env = { ...process.env };
  for (const key of Object.keys(env)) if (key.toUpperCase().startsWith("GIT_")) delete env[key];
  const git = (...args: string[]) => execFileSync("git", ["rev-parse", ...args], {
    cwd: root, env, encoding: "utf8", stdio: ["ignore", "pipe", "ignore"], timeout: 1000, windowsHide: true,
  }).trim();
  try {
    if (realpathSync(git("--show-toplevel")) !== realpathSync(root)) return "";
    return formatBuildInfo({ branch: git("--abbrev-ref", "HEAD"), commit: git("--verify", "HEAD^{commit}") });
  } catch { return ""; }
}
