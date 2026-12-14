import assert from "node:assert/strict";
import test from "node:test";
import { readBackendRegistry } from "../build/backend-sources.mjs";
import { backendRegistry, installBackendRegistry, memoryEngines, sourceOf } from "../src/lib/sources.ts";
import { engineLabel, engineOfSource, runtimeEngineLabel, sessionSourceLabel, sourceLabel, sourceTag } from "../src/lib/models.ts";
import { engineName } from "../src/lib/memory.ts";
import { permissionsFor, startingLevel } from "../src/lib/vocab.ts";
import { setLanguage } from "../src/lib/locale.ts";
import { buildModelMenu } from "../src/components/modelMenu.ts";


test("page seed is the Python registry and keeps sources, runtimes and historical authors distinct", () => {
  assert.deepEqual(backendRegistry(), readBackendRegistry());
  assert.equal(sourceOf("api:grok-subscription").id, "grok");
  assert.equal(sourceOf("api:grok-subscription").capabilities.steering, "harness");
  assert.deepEqual(sourceOf("factory").capabilities, {
    steering: "initialize", retractBeforeAdmissionVersion: 2, sessionList: "index",
  });
  assert.equal(sourceOf("devin").capabilities.sessionList, "session/list");
  assert.equal(sourceOf("antigravity").capabilities.steering, "undeclared");
  assert.equal(engineOfSource("api:grok-subscription"), engineOfSource("api:custom"));
  assert.equal(engineOfSource("chatgpt"), "wittyharness");
  assert.equal(engineOfSource("api:grok-subscription"), "wittyharness");
  assert.equal(sourceOf("wittyharness"), undefined);
  assert.equal(runtimeEngineLabel("chatgpt"), "WittyHarness");
  assert.deepEqual(permissionsFor("chatgpt"), permissionsFor("wittyharness"));
  assert.equal(engineName("chatgpt"), engineName("wittyharness"));
  assert.equal(engineLabel("chatgpt"), "ChatGPT Plan");
  assert.equal(runtimeEngineLabel(engineOfSource("chatgpt")), "WittyHarness");
  for (const [id, label] of Object.entries({ codex: "Codex", claude: "Claude Code", droid: "Droid" })) assert.equal(engineName(id), label);
  assert.equal(sourceLabel("not-a-known-source"), "未知");
  assert.equal(sourceTag("not-a-known-source"), "未知");
  setLanguage("en-US");
  try {
    assert.equal(engineLabel("api:grok-subscription"), "Grok Plan");
    assert.equal(sourceTag("chatgpt"), "Subscription");
  } finally {
    setLanguage("zh-CN");
  }
});


test("sidebar distinguishes missing source metadata, native engines and Fusion", () => {
  const settings = { model: "chatgpt:unresolved" };
  const label = (engine, fusion = false, models = []) => sessionSourceLabel({ settings, engine, fusion }, models, []);
  for (const engine of [undefined, "chatgpt", "wittyharness", "unknown"]) assert.equal(label(engine), "未知");
  for (const engine of ["devin", "factory", "antigravity"]) {
    assert.equal(label(engine), engineLabel(engine));
    assert.equal(label(engine, true), "WittyFusion");
  }
  const models = [{ id: settings.model, source: "chatgpt" }];
  assert.equal(label("wittyharness", false, models), "ChatGPT Plan");
  assert.equal(label("wittyharness", true, models), "WittyFusion");
  setLanguage("en-US");
  try {
    assert.equal(label("chatgpt"), "Unknown");
  } finally {
    setLanguage("zh-CN");
  }
});

test("bootstrap metadata drives a new source without another engine, label or permission list", () => {
  const original = backendRegistry();
  const source = {
    ...original.sources[0], id: "synthetic-source", engine: "synthetic-engine", prefix: "synthetic:",
    labelKey: "source.factory", engineLabelKey: "source.factory", memoryAuthor: "Synthetic Native",
    permissionProfile: "harness", permissions: ["full", "ask"], defaultPermission: "full",
  };
  installBackendRegistry({ ...original, sources: [...original.sources, source], memoryAuthors: { ...original.memoryAuthors, [source.engine]: source.memoryAuthor } });
  try {
    assert.equal(engineOfSource("synthetic-source"), source.engine);
    assert.equal(engineLabel("synthetic:model"), "Factory");
    assert.equal(runtimeEngineLabel(source.engine), "Factory");
    assert.equal(engineName(source.engine), "Synthetic Native");
    assert(memoryEngines().includes(source.engine));
    assert.deepEqual(permissionsFor(source.engine).map((level) => level.value), ["full", "ask"]);
    assert.equal(startingLevel(source.engine), "full");
    const model = { id: "synthetic:model", source: source.id, label: "Synthetic model", efforts: [], defaultEffort: "", window: 128000 };
    const menu = buildModelMenu({ models: [model], providers: [], current: model.id, devin: { enabled: false }, chatgpt: { enabled: false }, onPick() {}, onManage() {} });
    assert(menu.some((item) => item.id === model.id && !item.disabled));
  } finally {
    installBackendRegistry(original);
  }
});
