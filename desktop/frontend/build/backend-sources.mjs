// Build and plain-Node checks read the same public registry that app.init supplies to the page.
export function readBackendRegistry() {
  const process = globalThis.process;
  const { existsSync } = process.getBuiltinModule("node:fs");
  const { execFileSync } = process.getBuiltinModule("node:child_process");
  const { fileURLToPath } = process.getBuiltinModule("node:url");
  const { dirname, resolve } = process.getBuiltinModule("node:path");
  const root = resolve(dirname(fileURLToPath(import.meta.url)), "../../..");
  const local = [resolve(root, ".venv/Scripts/python.exe"), resolve(root, ".venv/bin/python")].find(existsSync);
  const python = process.env.WITTYCODE_TEST_PYTHON || local || "python";
  return JSON.parse(execFileSync(python, ["-m", "core.provider.sources"], { cwd: root, encoding: "utf8" }));
}
