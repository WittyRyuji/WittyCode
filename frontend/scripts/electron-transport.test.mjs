import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { commands } from "../../desktop/ui/commands.ts";
import { ElectronTransport } from "../src/transport.ts";

test("every renderer contract method has an explicit desktop validator and no extra method is exposed", () => {
  const source = readFileSync(new URL("../../desktop/frontend/protocol.ts", import.meta.url), "utf8");
  const live = [...source.matchAll(/^  "([a-zA-Z.]+)": \{ params:/gm)].map(row => row[1]);
  assert(live.length > 100);
  assert.deepEqual(Object.keys(commands).sort(), live.sort());
  assert.equal(commands["app.init"](new Date()), false);
  assert.equal(commands["session.new"]({ projectId: undefined, settings: { mode: "auto" } }), true);
  assert.equal(commands["session.send"]({ text: "Hello" }), false);
  assert.equal(commands["session.send"]({ id: "c1", text: "Hello", unexpected: true }), false);
  assert.equal(commands["files.open"]({ id: "c1", path: "demo.txt", how: "run" }), false);
  assert.equal(commands["attachments.full"]({ attachmentId: "d1" }), false);
  assert.equal(commands["attachments.full"]({ id: "c1", attachmentId: "d1" }), true);
});

test("Electron transport forwards named commands and delivered events without a generic IPC handle", async () => {
  const calls = [];
  const events = [];
  let deliver;
  const transport = new ElectronTransport({
    commands: { "session.send": async (params) => { calls.push(params); return { ok: true }; } },
    onEvent: (callback) => { deliver = callback; return () => {}; },
  });
  transport.onEvent((...args) => events.push(args));
  deliver("notice", { text: "断开" });
  assert.deepEqual(events, [["notice", { text: "断开" }]]);
  const input = { id: "c1", text: "hello" };
  assert.deepEqual(await transport.call("session.send", input), { ok: true });
  await assert.rejects(transport.call("unknown.call"), /没有这个桌面操作/);
  await assert.rejects(transport.call("constructor"), /没有这个桌面操作/);
  assert.deepEqual(calls, [input]);
});

test("Electron transport does not retry a request rejected by a lost service", async () => {
  let attempted = 0;
  const transport = new ElectronTransport({
    commands: { "session.send": async () => { attempted++; throw new Error("后台已断开"); } },
    onEvent: () => () => {},
  });
  await assert.rejects(transport.call("session.send", { id: "c1", text: "hello" }), /后台已断开/);
  assert.equal(attempted, 1);
});
