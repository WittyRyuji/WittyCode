import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { commands } from "../../ui/host/commands.ts";
import { CallError, ElectronTransport } from "../src/transport.ts";
import { importMessage, messageOf } from "../src/lib/errors.ts";
import { setLanguage } from "../src/lib/locale.ts";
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
  await assert.rejects(transport.call("unknown.call"), /\[404\] 没有这个操作/);
  await assert.rejects(transport.call("constructor"), /\[404\] 没有这个操作/);
  assert.deepEqual(calls, [input]);
});

test("Electron transport does not retry a request rejected by a lost service", async () => {
  let attempted = 0;
  const transport = new ElectronTransport({
    commands: { "session.send": async () => { attempted++; throw new Error("private pipe details"); } },
    onEvent: () => () => {},
  });
  await assert.rejects(transport.call("session.send", { id: "c1", text: "hello" }), (error) => {
    assert.equal(error.payload.ErrorCode, 503);
    assert.match(error.message, /未重新发送/);
    assert(!error.message.includes("private"));
    return true;
  });
  assert.equal(attempted, 1);
});

test("host refusals and pipe failures use the active catalog even if the service has disappeared", async () => {
  let emit;
  const command = async () => ({ ok: false, reason: "app.host.invalid", error: { ErrorCode: 400, ErrorMsg: "base", ErrorDetail: "" } });
  const transport = new ElectronTransport({ commands: { "app.init": command }, onEvent: callback => { emit = callback; } });
  const seen = [];
  transport.onEvent((name, payload) => seen.push([name, payload]));
  try {
    for (const [locale, invalid, lost] of [["zh-CN", /来源或参数无效/, /未重新发送/], ["en-US", /Invalid desktop command/, /No action was resent/]]) {
      setLanguage(locale);
      await assert.rejects(transport.call("app.init"), error => {
        assert.equal(error.payload.ErrorCode, 400);
        assert.match(error.payload.ErrorMsg, invalid);
        return true;
      });
      emit("host.disconnected", { reason: "app.host.disconnected" });
      const [name, payload] = seen.pop();
      assert.equal(name, "host.disconnected");
      assert.match(payload.text, lost);
      assert.equal(payload.error.ErrorCode, 503);
    }
  } finally { setLanguage("zh-CN"); }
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
    assert.deepEqual(messageOf(error), payload);
    assert.deepEqual(importMessage({ ...payload, title: "private title" }, "fallback"), payload);
    assert.equal(importMessage({}, "legacy"), "legacy");
    assert.equal(messageOf(new Error("local")), "local");
    return true;
  });
  assert.deepEqual(notices, []);
  service.close();
});
