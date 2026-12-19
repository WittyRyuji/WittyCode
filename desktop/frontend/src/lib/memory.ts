import { t } from "./locale.ts";
// How the shared memory's notes and changes read on the page. Pure functions (the unit script runs them as they are).

import type { MemoryChange, MemoryEntry, MemoryKind, MemoryWho } from "../../types";
import { memoryAuthor, runtimeEngine } from "./sources.ts";

export const KINDS: { id: MemoryKind; label: string; hint: string }[] = [
  { id: "preference", get label() { return t("memory.preference"); }, get hint() { return t("memory.preference_hint"); } },
  { id: "convention", get label() { return t("memory.convention"); }, get hint() { return t("memory.convention_hint"); } },
  { id: "pitfall", get label() { return t("memory.pitfall"); }, get hint() { return t("memory.pitfall_hint"); } },
  { id: "fact", get label() { return t("memory.fact"); }, get hint() { return t("memory.fact_hint"); } },
];

export const kindLabel = (kind: string) => KINDS.find((k) => k.id === kind)?.label ?? kind;

export const engineName = (engine: string) => memoryAuthor(engine) || t("memory.agent");

/** "我" / "Devin" / "应用整理" / "未知": who wrote or changed a note ("应用整理": WittyCode itself, after a turn). */
export function whoName(who: MemoryWho): string {
  if (who.kind === "user") return t("memory.me");
  if (who.kind === "app") return t("memory.app");
  if (who.kind === "agent") return engineName(who.engine);
  return t("memory.unknown");
}

/** The conversation an agent worked in when it wrote, when WittyCode knows which one it was (a row it can open). */
export function whoConversation(who: MemoryWho): { title: string; rowId: string } | null {
  return who.kind === "agent" && who.conversation && who.conversation.rowId ? { title: who.conversation.title, rowId: who.conversation.rowId } : null;
}

const VERBS: Record<MemoryChange["op"], string> = { create: "memory.wrote", update: "memory.changed", forget: "memory.removed", restore: "memory.recovered" };

export const changeVerb = (op: MemoryChange["op"]) => VERBS[op] ? t(VERBS[op]) : op;

/** A change the user has not looked at yet (the page marks all up to `seen` as looked at). */
export const isUnseen = (change: Pick<MemoryChange, "seq">, seen: number) => change.seq > seen;

/** Where a note applies: "全局", or the project folder's name. */
export const scopeLabel = (entry: Pick<MemoryEntry, "scope" | "projectName">) => (entry.scope === "global" ? t("memory.global") : entry.projectName || t("memory.project"));

/** "Devin 写入" / "我写入" / "Devin 写入，我改过": the source line under a note's title. */
export function sourceLine(entry: Pick<MemoryEntry, "source" | "editor" | "rev">): string {
  const wrote = t("memory.by", { author: named(entry.source) });
  if (entry.rev <= 1) return wrote;
  const sameEditor = entry.editor.kind === entry.source.kind && (entry.editor.kind !== "agent" || (entry.source.kind === "agent" && runtimeEngine(entry.editor.engine) === runtimeEngine(entry.source.engine)));
  return sameEditor ? wrote : t("memory.editor", { source: wrote, editor: named(entry.editor) });
}

/** A Latin name in front of Chinese gets a space (`Devin 写入`), 我 does not (`我写入`). */
const named = (who: MemoryWho) => {
  const name = whoName(who);
  return /[A-Za-z]$/.test(name) ? t("memory.latin_author", { name }) : name;
};

/** The same folder, whichever way it is written (Python keeps a project's path as `d:\work\app`; the sidebar's id may
 *  carry the capitals or slashes the user typed). */
export const samePath = (a: string, b: string) => a.replace(/[\\/]+$/, "").replace(/\//g, "\\").toLowerCase() === b.replace(/[\\/]+$/, "").replace(/\//g, "\\").toLowerCase();

/** Tags typed in one field: separated by commas (Chinese ones too) or spaces, no empty ones, no repeats. */
export function parseTags(text: string): string[] {
  const out: string[] = [];
  for (const raw of text.split(/[,，、\s]+/)) {
    const tag = raw.trim();
    if (tag && !out.includes(tag)) out.push(tag);
  }
  return out;
}
