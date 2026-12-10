// Exercise the host's independent writer with the same profile and lock as the Python service.
import assert from "node:assert/strict";
import { mkdtempSync, readdirSync, readFileSync, rmSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import { writeHostError } from "../host/errorLog";

test("host failures use the isolated profile and append complete safe JSON", async () => {
  const work = process.env.WITTYCODE_TEST_WORK;
  const python = process.env.WITTYCODE_TEST_PYTHON;
  assert.ok(work && python, "Run through the managed test entry with its Python executable");
  const profile = mkdtempSync(join(work, "host-error-log-"));
  try {
    await Promise.all([
      writeHostError(python, join(profile, "settings.json"), "app.host.disconnected"),
      writeHostError(python, join(profile, "settings.json"), "app.host.start_failed"),
    ]);
    const logs = join(profile, "logs");
    const rows = readdirSync(logs).filter(name => name.endsWith(".log"))
      .flatMap(name => readFileSync(join(logs, name), "utf8").trim().split("\n").map(line => JSON.parse(line)));
    assert.equal(rows.length, 2);
    assert.deepEqual(rows.map(row => row.reason).sort(), ["app.host.disconnected", "app.host.start_failed"]);
    assert.ok(rows.every(row => row.ErrorCode === 503 && row.sent === "unknown"));
  } finally {
    rmSync(profile, { recursive: true });
  }
});
