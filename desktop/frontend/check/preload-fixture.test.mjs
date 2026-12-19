import assert from "node:assert/strict";
import { setTimeout } from "node:timers/promises";
import test from "node:test";
import { runInNewContext } from "node:vm";
import { fakeBackendScripts } from "./fake-backend.mjs";

function instantiate(config) {
  const { scripts } = fakeBackendScripts(config);
  const window = {};
  for (const source of scripts) runInNewContext(source, { window, setTimeout: globalThis.setTimeout });
  return window;
}

test("renderer fixture exposes only named preload commands, with no generic host access", async () => {
  const window = instantiate({});
  assert.equal(window.qt, undefined);
  assert.equal(window.require, undefined);
  assert.equal(window.wittycode.call, undefined);
  assert.equal(Object.hasOwn(window.wittycode.commands, "unknown.operation"), false);
  assert.equal(typeof window.wittycode.commands["app.init"], "function");
  window.__fake.failNext("app.init", "synthetic refusal");
  assert.deepEqual(JSON.parse(JSON.stringify(await window.wittycode.commands["app.init"]({}))), { ok: false, error: "synthetic refusal" });
  assert.equal(window.__fake.calls[0].method, "app.init");
});

test("renderer fixture event subscription delivers structured values and can unsubscribe", async () => {
  const window = instantiate({});
  const events = [];
  const close = window.wittycode.onEvent((name, value) => events.push([name, value.text]));
  window.__fake.emit("notice", { text: "就绪" });
  await setTimeout(0);
  assert.deepEqual(events, [["notice", "就绪"]]);
  close();
  window.__fake.emit("notice", { text: "already detached" });
  await setTimeout(0);
  assert.equal(events.length, 1);
});
