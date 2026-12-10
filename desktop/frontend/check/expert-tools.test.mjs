import assert from "node:assert/strict";
import test from "node:test";
import { defaultExpertTools, toolsFromMarkdown, withExpertTools } from "../src/lib/expertTools.ts";

test("expert tools use type defaults only when a tools header is absent", () => {
  assert.deepEqual(defaultExpertTools("execute"), ["read", "edit", "exec"]);
  assert.deepEqual(defaultExpertTools("observe"), ["read"]);
  assert.deepEqual(toolsFromMarkdown("---\n---\nBody", ["read", "exec"]), ["read", "exec"]);
  assert.deepEqual(toolsFromMarkdown("---\ntools:\n---\nBody", ["read"]), []);
  assert.deepEqual(toolsFromMarkdown("---\ntools: all\n---\nBody", ["read"]), ["all"]);
});

test("tool choices write the Markdown header without changing the body or other fields", () => {
  for (const newline of ["\n", "\r\n"]) {
    const source = ["---", "name: Fixture", "description: Keep: punctuation", "tools: read", "---", "  Body", "", "---", "tools: this is body text"].join(newline);
    const updated = withExpertTools(source, ["edit", "exec"]);
    assert.equal(updated, source.replace("tools: read", "tools: edit, exec"));
    assert.deepEqual(toolsFromMarkdown(updated, []), ["edit", "exec"]);
    const all = withExpertTools(updated, ["all", "read"]);
    assert.deepEqual(toolsFromMarkdown(all, []), ["all"]);
    assert.equal(withExpertTools(all, []), source.replace("tools: read", "tools: "));
  }
});

test("empty front matter and documents without a header can acquire a tool selection", () => {
  assert.equal(withExpertTools("---\n---\nBody", ["all"]), "---\ntools: all\n---\nBody");
  assert.equal(withExpertTools("Body", ["read"]), "---\ntools: read\n---\nBody");
  const source = "\uFEFF---\r\ndescription: Fixture\r\n---\r\nBody";
  assert.equal(withExpertTools(source, ["exec"]), source.replace("---\r\nBody", "tools: exec\r\n---\r\nBody"));
});
