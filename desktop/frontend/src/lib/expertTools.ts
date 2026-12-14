export const EXPERT_TOOLS = [
  { id: "all", labelKey: "expert.all" },
  { id: "read", labelKey: "expert.read" },
  { id: "edit", labelKey: "common.edit" },
  { id: "exec", labelKey: "fusion.expert.execute" },
];

const FRONT = /^(\uFEFF?---[ \t]*\r?\n)((?:[^\n]*\n)*?)(---[ \t]*(?:\r?\n|$))/;
const TOOLS = /^[ \t]*tools[ \t]*:([^\r\n]*)/m;

export function defaultExpertTools(workType: string): string[] {
  return workType === "execute" || workType === "manage" ? ["read", "edit", "exec"]
    : workType === "observe" ? ["read"] : ["read", "exec"];
}

export function toolsFromMarkdown(markdown: string, defaults: readonly string[]): string[] {
  const header = FRONT.exec(markdown);
  const field = header && TOOLS.exec(header[2]!);
  const values = field ? field[1]!.split(",").map((value) => value.trim()).filter(Boolean) : [...defaults];
  return values.includes("all") ? ["all"] : [...new Set(values)];
}

export function withExpertTools(markdown: string, tools: readonly string[]): string {
  const values = tools.includes("all") ? ["all"] : EXPERT_TOOLS.filter((item) => tools.includes(item.id)).map((item) => item.id);
  const field = `tools: ${values.join(", ")}`;
  const header = FRONT.exec(markdown);
  if (!header) return `---\n${field}\n---\n${markdown}`;
  const newline = header[1]!.endsWith("\r\n") ? "\r\n" : "\n";
  const body = TOOLS.test(header[2]!) ? header[2]!.replace(TOOLS, field) : `${header[2]}${field}${newline}`;
  return `${header[1]}${body}${header[3]}${markdown.slice(header[0].length)}`;
}
