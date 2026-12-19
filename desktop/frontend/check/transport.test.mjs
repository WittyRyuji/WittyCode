import assert from "node:assert/strict";
import test from "node:test";
import { CALL_TIMEOUT_MS, CallError, ElectronTransport } from "../src/transport.ts";

test("model handoffs can outlive the RPC timeout, while ordinary settings retain it", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const sent = [];
  const pending = (method) => (params) => new Promise((resolve, reject) => {
    sent.push({ method, params, resolve, reject });
  });
  const transport = new ElectronTransport({
    commands: Object.fromEntries(["session.choose", "fusion.changeMain", "session.send"].map(method => [method, pending(method)])),
    onEvent() { return () => {}; },
  });
  const model = transport.call("session.choose", { id: "demo", field: "model", value: "fusion" });
  const main = transport.call("fusion.changeMain", { id: "demo", model: "chatgpt:demo" });
  const rejected = assert.rejects(main, /未切换/);
  const defaults = transport.call("session.choose", { field: "model", value: "chatgpt:demo" }).catch((error) => error);
  const reasoning = transport.call("session.choose", { id: "demo", field: "reasoning", value: "high" }).catch((error) => error);
  const sending = transport.call("session.send", { id: "demo", text: "Continue with Fusion" });
  t.mock.timers.tick(CALL_TIMEOUT_MS + 1);
  assert(await defaults instanceof CallError);
  assert(await reasoning instanceof CallError);
  sent[0].resolve({ ok: true, value: { ok: true } });
  sent[1].resolve({ ok: false, error: { ErrorCode: 499, ErrorMsg: "原模型压缩已停止，未切换。", ErrorDetail: "" } });
  sent[4].resolve({ ok: true, value: { ok: true } });
  assert.deepEqual(await model, { ok: true });
  assert.deepEqual(await sending, { ok: true });
  await rejected;
  assert.equal(sent.length, 5, "no host call is replayed after a UI deadline");
});
