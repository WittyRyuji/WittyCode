import assert from "node:assert/strict";
import test from "node:test";
import { engineOfSource, sourceLabel, sourceTag } from "../src/lib/models.ts";
import { permissionsFor, startingLevel } from "../src/lib/vocab.ts";
import { buildModelMenu } from "../src/components/modelMenu.ts";
import { commands } from "../../ui/host/commands.ts";

const model = { id: "antigravity:test-gemini", label: "Synthetic Gemini", source: "antigravity", efforts: ["low", "high"], defaultEffort: "high", window: 0 };

test("Antigravity uses its registered native source, model menu and permission scale", () => {
  assert.equal(engineOfSource(model.source), "antigravity");
  assert.equal(sourceLabel(model.source), "Antigravity");
  assert.equal(sourceTag(model.source), "原生");
  assert.equal(startingLevel(model.source), "code");
  assert.deepEqual(permissionsFor(model.source).map((row) => row.value), ["ask", "code", "full"]);
  const menu = buildModelMenu({ models: [model], providers: [], devin: { enabled: false }, chatgpt: { enabled: false }, current: model.id, onPick() {}, onManage() {} });
  assert(menu.some((row) => row.id === model.id && !row.disabled));
  assert(menu.some((row) => row.heading && row.label === "ANTIGRAVITY"));
});

test("Antigravity settings commands cross the same named host bridge as other sources", () => {
  assert(commands["antigravity.account"]({ refresh: true }));
  for (const params of [{ path: "agy.exe" }, { enabled: true }, { path: "", enabled: false }]) {
    assert(commands["antigravity.configure"](params));
  }
});
