import assert from "node:assert/strict";
import test from "node:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import ReactMarkdown from "react-markdown";
import { chatPaths } from "../src/lib/pathref.ts";
import { chatPlugins, plugins, streamingPlugins } from "../src/lib/chatMarkdown.ts";

function paths(text) {
  const parts = chatPaths(text);
  assert.equal(parts.map(part => part.path ?? part).join(""), text);
  return parts.flatMap(part => part.path ?? []);
}

const render = (source, remarkPlugins = chatPlugins) => renderToStaticMarkup(createElement(ReactMarkdown, { remarkPlugins }, source));
const links = html => [...html.matchAll(/<span class="chat-path">([^<]+)<\/span>/g)].map(m => m[1]);

test("chat references preserve punctuation, balanced filenames and the user's literal text", () => {
  const files = ["D:\\src\\app.ts:3", "C:/src/main.c:2-8", "/tmp/a.md", "./docs/说明(1).md", "../src/[id].tsx:2", "notes.txt", "文档/示例（甲）.md"];
  const text = `检查：（${files.join("），（")}）。`;
  assert.deepEqual(paths(text), files);
  assert.deepEqual(links(render(text)), files);
  assert.deepEqual(paths('见 "C:\\local folder\\报告 (1).docx"，和 (src/test(a).py:7).'), ["C:\\local folder\\报告 (1).docx", "src/test(a).py:7"]);
  assert.deepEqual(paths("**原文** [a.md](b.md) [a.md][doc] ![图片](a.png) `x.py` ```js\nlet a = x.md\n```\nREADME.md"), ["README.md"]);
});

test("ambiguous fragments and remote addresses never produce a local tail", () => {
  const text = "https://example.test/docs/a.md?ref=lib/b.ts www.example.test/x.py localhost:3000/src/a.ts [::1]:80/c.py //host/dir/b.ts user@example.md x=lib/test.py bad).py a.md未完 self.state read/write";
  assert.deepEqual(paths(text), []);
  assert.deepEqual(paths("https://example.test/x,y.txt localhost:80/docs/dir;a.py，lib/a(b(c)).go"), ["lib/a(b(c)).go"]);
  assert.deepEqual(links(render(text)), []);
});

test("only ordinary chat text gets a path; existing links, math, code and media keep their labels and destinations", () => {
  const source = [
    "**src/main.ts:5**， [docs/x.md](docs/a.md) [docs/y.md][id] [\u0060docs/z.md\u0060](docs/z.txt)",
    "https://example.test/docs/a.md localhost:3123/docs/b.md ![pic.png](out/pic.png) [preview.mp4](out/video.mp4)",
    "`src/old.ts` `cat plain.txt` $eq.py$ other.md",
    "\n```txt\nsrc/code.ts\n```\n\n[id]: https://example.test/r.md",
  ].join("\n");
  const html = render(source);
  assert.deepEqual(links(html), ["src/main.ts:5", "other.md"]);
  assert.ok(html.includes('<a href="docs/a.md">docs/x.md</a>'));
  assert.ok(html.includes('<a href="https://example.test/r.md">docs/y.md</a>'));
  assert.ok(html.includes('<a href="docs/z.txt"><code class="linked-code">docs/z.md</code></a>'));
  assert.ok(html.includes('<a href="http://localhost:3123/docs/b.md">'));
  assert.ok(html.includes('<a href="https://example.test/docs/a.md">'));
  assert.ok(html.includes('<img src="out/pic.png" alt="pic.png"/>'));
  assert.ok(html.includes('<a href="out/video.mp4">preview.mp4</a>'));
  assert.ok(html.includes("<code>src/old.ts</code>"));
  assert.deepEqual(links(render(source, plugins)), []);
});

test("a streaming right edge waits for the rest of the extension and line range, not for the whole answer", () => {
  const prefix = "src/first.ts，localhost:81/a.py 后续：";
  for (const tail of ["docs/a.m", "docs/a.md", "docs/a.md:", "docs/a.md:3", "docs/a.md:3-", "docs/a.md:3-9"]) {
    assert.deepEqual(links(render(prefix + tail, streamingPlugins)), ["src/first.ts"], tail);
  }
  const complete = prefix + "docs/a.md:3-9";
  for (const boundary of ["。", " ", "\n", "，下一个"]) {
    assert.deepEqual(links(render(complete + boundary, streamingPlugins)), ["src/first.ts", "docs/a.md:3-9"]);
  }
  assert.deepEqual(links(render(complete)), ["src/first.ts", "docs/a.md:3-9"]);
});
