// The desktop catalogs, desktop/localization/<locale>.md: the same files the Python side reads. The build discovers
// every language file, so a new language is a new file and no code. en-US is the base.

type Disk = { readdirSync(path: URL): string[]; readFileSync(path: URL, encoding: "utf8"): string };
// Plain Node (the unit tests) reads the same files from disk; the page build inlines them, and the page has no `process`.
const disk = (globalThis as { process?: { getBuiltinModule?: (id: string) => unknown } }).process?.getBuiltinModule?.("node:fs") as Disk | undefined;
const FOLDER = new URL(/* @vite-ignore */ "../../../localization/", import.meta.url);
const FILES: Record<string, string> = disk
  ? Object.fromEntries(disk.readdirSync(FOLDER).filter((name) => name.endsWith(".md")).map((name) => [name, disk.readFileSync(new URL(name, FOLDER), "utf8")]))
  : (import.meta.glob("../../../localization/*.md", { query: "?raw", import: "default", eager: true }) as Record<string, string>);
const KEY = /^([a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*): (.+)$/;
const ARG = /\{([a-z][a-z0-9_]*)\}/g;
export const BASE = "en-US";

/** One catalog: `key: "JSON string"` per line, blank and `#` lines ignored; anything else is refused. */
export function readCatalog(text: string): Record<string, string> {
  const table: Record<string, string> = {};
  text.split(/\r?\n/).forEach((raw, index) => {
    const line = raw.trim();
    if (!line || line.startsWith("#")) return;
    const match = KEY.exec(line);
    const value: unknown = match ? JSON.parse(match[2]) : undefined;
    if (!match || match[1] in table || typeof value !== "string" || !value.trim() || /[{}]/.test(value.replace(ARG, "")))
      throw new Error(`Invalid catalog entry on line ${index + 1}`);
    table[match[1]] = value;
  });
  return table;
}

export const CATALOGS: Record<string, Record<string, string>> = Object.fromEntries(
  Object.entries(FILES).map(([path, text]) => [path.slice(path.lastIndexOf("/") + 1, -".md".length), readCatalog(text)]),
);

let language = "zh-CN";

/** An explicit supported language, else the base. */
export function setLanguage(wanted: string) {
  const family = (name: string) => name.split("-")[0].toLowerCase();
  language = Object.keys(CATALOGS).find((name) => name.toLowerCase() === wanted.toLowerCase())
    ?? Object.keys(CATALOGS).find((name) => family(name) === family(wanted)) ?? BASE;
}

/** The text of a key; a missing entry falls back to the base, then shows the key itself (and says so in the console). */
export function t(key: string, values: Record<string, string | number> = {}): string {
  const template = CATALOGS[language]?.[key] ?? CATALOGS[BASE]?.[key];
  if (template === undefined) {
    console.warn(`Missing catalog key ${key}`);
    return key;
  }
  return template.replace(ARG, (whole, name: string) => (name in values ? String(values[name]) : whole));
}
