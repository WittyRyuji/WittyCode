// Check the production page and the Electron host, not mock scenes, model instructions or comments.
import { readFileSync, readdirSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { join } from "node:path";
import { parseSync } from "vite";
import { BASE, CATALOGS } from "../src/lib/locale.ts";

const root = fileURLToPath(new URL("../", import.meta.url));
const base = CATALOGS[BASE];
const design = new Set(["src/components/Review.tsx", "src/components/StyleGuide.tsx", "src/lib/params.ts"]);
const labels = new Set(["title", "aria-label", "alt", "placeholder", "label", "hint", "confirmLabel", "description"]);
// Product names, protocol labels, units, shortcuts and literal examples (not translatable prose).
const allowed = new Set([
  "WittyCode", "WITTY LOONG", "Fusion", "OpenAI", "Anthropic", "DEVIN", "CHATGPT PLAN", "ChatGPT Plan",
  "OAuth · WittyCode Harness", "API ·", "API Provider", "Base URL", "API Key", "Bedrock API Key", "AWS", "English",
  "Anthropic Messages", "OpenAI Responses", "OpenAI Chat Completions", "AWS Bedrock Converse",
  "Off", "Minimal", "Low", "Medium", "High", "XHigh", "Max", "Ultra", "Fast", "UltraFast", "Auto", "Plan",
  "Context", "Token", "tokens", "token", "TPS", "In", "Out", "GiB", "· v", "v", "Ctrl+N", "Ctrl+,",
  "numbered-reply", "numbered-reply:", "AGENTS.md", "models.json", "customModels", "devin acp", "devin",
  "https://api.example.com/v1", "us-west-2", "my-aws-profile", "OPENROUTER_API_KEY, OPENROUTER_API_KEY_2",
  "Authorization: Bearer", "X-Custom-Header", '{"temperature": 0.7, "top_p": 0.9}', '{"off": {"thinking": {"type": "disabled"}}}',
]);
const retained = {
  "src/components/AddMcp.tsx": ["demo"],
  "src/components/ExpertCatalog.tsx": ["Coder", "Runner", "QualitySampler", "Observer"], // sample identity files
  "src/lib/copyChat.ts": ["这是什么意思，解释一下："], // inserted user prompt
  "../ui/host/main.ts": ["WittyCode · 设计预览"], // no preload, design preview only
  "../ui/host/webPreview.ts": ["无法预览此 HTML 文件。"], // internal exception, not the page message
};

export function problems(path, source) {
  const { program, errors } = parseSync(path, source);
  if (errors.length) throw new Error(`${path}: ${JSON.stringify(errors)}`);
  const found = [];
  function report(node, text) {
    found.push(`${path}:${source.slice(0, node.start).split("\n").length}: ${text}`);
  }
  function visit(node, parent, visible = false) {
    if (!node || typeof node !== "object") return;
    if (Array.isArray(node)) return node.forEach((n) => visit(n, parent, visible));
    if (node.type === "CallExpression" && node.callee.name === "t") {
      const [first, args] = node.arguments;
      if (first?.type === "Literal") {
        const key = first.value;
        if (!(key in base)) report(node, `missing key ${key}`);
        else if (!args || (args.type === "ObjectExpression" && args.properties.every((p) => p.type === "Property" && !p.computed))) {
          const provided = new Set(args?.properties.map((p) => p.key.name ?? p.key.value));
          for (const [, name] of base[key].matchAll(/\{([a-z][a-z_0-9]*)\}/g))
            if (!provided.has(name)) report(node, `${key} needs ${name}`);
        }
      }
    }
    if (node.type === "JSXText" || node.type === "TemplateElement" || (node.type === "Literal" && typeof node.value === "string")) {
      const text = (node.type === "TemplateElement" ? node.value.cooked : node.value)?.trim();
      const exception = path === "src/components/ExpertCatalog.tsx" && text?.startsWith("---\ndescription:") ? parent.key?.name : text;
      if (text && (/\p{Script=Han}/u.test(text) || ((visible || node.type === "JSXText") && /[a-z]/i.test(text)))
          && !allowed.has(text) && !retained[path]?.includes(exception)) report(node, text);
      return;
    }
    for (const [key, child] of Object.entries(node)) {
      if (!child || typeof child !== "object") continue;
      const shown = (node.type === "JSXAttribute" && key === "value" && labels.has(node.name.name))
        || (node.type === "Property" && key === "value" && labels.has(node.key.name))
        || (node.type === "JSXExpressionContainer" && (visible || parent.type === "JSXElement"))
        || (visible && ((node.type === "ConditionalExpression" && key !== "test") || (node.type === "LogicalExpression" && key === "right") || (node.type === "TemplateLiteral" && key === "quasis")));
      visit(child, node, shown);
    }
  }
  visit(program);
  return found;
}

const issues = [];
for (const folder of ["src", "page", "../ui/host"]) {
  for (const name of readdirSync(join(root, folder), { recursive: true })) {
    const path = `${folder}/${name.replaceAll("\\", "/")}`;
    if (!/\.tsx?$/.test(path) || path.startsWith("src/mock/") || design.has(path)) continue;
    issues.push(...problems(path, readFileSync(join(root, path), "utf8")));
  }
}
if (issues.length) {
  console.error(issues.join("\n"));
  process.exitCode = 1;
} else console.log("Page catalogs and display strings checked.");
