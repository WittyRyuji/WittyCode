import assert from "node:assert/strict";
import test from "node:test";
import { initializePage } from "../../desktop/frontend/page/startup.ts";

function fixture() {
  const { promise, resolve, reject } = Promise.withResolvers();
  const seen = [];
  let emit;
  const initialized = initializePage({
    listen: receive => { emit = receive; },
    load: () => promise,
    snapshot: value => seen.push(value),
    deliver: (name, payload) => seen.push([name, payload]),
    ready: () => seen.push("ready"),
    failed: error => seen.push(error.message),
  });
  return { seen, emit, resolve, reject, initialized };
}

test("window controls are immediate; session deltas wait for the first snapshot and keep their order", async () => {
  const f = fixture();
  f.emit("session", 1);
  f.emit("window", 2);
  f.emit("turns", 3);
  assert.deepEqual(f.seen, [["window", 2]]);
  f.resolve("initial tabs");
  await f.initialized;
  f.emit("turns", 4);
  assert.deepEqual(f.seen, [["window", 2], "initial tabs", ["session", 1], ["turns", 3], "ready", ["turns", 4]]);
});

for (const disconnect of [false, true]) {
  test(`failed startup discards queued and late data, but still lets the host close (disconnect=${disconnect})`, async () => {
    const f = fixture();
    f.emit("session", 1);
    if (disconnect) {
      f.emit("host.disconnected", { text: "pipe closed" });
      f.resolve("stale snapshot");
    } else f.reject(new Error("init refused"));
    await f.initialized;
    f.emit("turns", 2);
    f.emit("sidebar", 3);
    f.emit("closeRequested", {});
    assert.deepEqual(f.seen, [
      ...(disconnect ? ["pipe closed", ["host.disconnected", { text: "pipe closed" }]] : ["init refused"]),
      ["closeRequested", {}],
    ]);
  });
}
