import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { commands } from "../../ui/host/commands.ts";
import { CallError, ElectronTransport } from "../src/transport.ts";
import { ServiceClient, ServiceError } from "../../ui/host/serviceClient.ts";
import { EventEmitter } from "node:events";
import { PassThrough } from "node:stream";

test("every renderer contract method has an explicit desktop validator and no extra method is exposed", () => {
  const source = readFileSync(new URL("../protocol.ts", import.meta.url), "utf8");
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
    commands: { "session.send": async (params) => { calls.push(params); return { ok: true, value: { ok: true } }; } },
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

test("structured service errors retain their code, localized message and safe detail through the renderer transport", async () => {
  const payload = { ErrorCode: 422, ErrorMsg: "Fusion 存档结构无效。", ErrorDetail: '{"line":7}' };
  const child = Object.assign(new EventEmitter(), { stdin: new PassThrough(), stdout: new PassThrough(), stderr: new PassThrough() });
  const notices = [];
  const service = new ServiceClient(child, () => {}, text => notices.push(text), async () => null);
  const transport = new ElectronTransport({
    commands: { "session.send": async params => {
      try { return { ok: true, value: await service.call("session.send", params) }; }
      catch (error) { assert(error instanceof ServiceError); return { ok: false, error: error.payload }; }
    } },
    onEvent: () => () => {},
  });
  const result = transport.call("session.send", { id: "synthetic", text: "Continue" });
  const data = Buffer.from(JSON.stringify({ kind: "reply", id: 1, ok: false, payload }));
  const header = Buffer.alloc(4);
  header.writeUInt32BE(data.length);
  child.stdout.write(Buffer.concat([header, data]));
  await assert.rejects(result, error => {
    assert(error instanceof CallError);
    assert.equal(error.message, "[422] Fusion 存档结构无效。");
    assert.deepEqual(error.payload, payload);
    return true;
  });
  assert.deepEqual(notices, []);
  service.close();
});
