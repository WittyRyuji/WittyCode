import type { ActivityBlock, Category, ToolItem } from "../../types";
import { t } from "./locale.ts";

const CATEGORY_KEYS: Record<Category, string> = {
  read: "activity.read",
  edit: "activity.edit",
  command: "activity.command",
  plan: "activity.plan",
  ask: "activity.ask",
  memory: "activity.memory",
  other: "activity.other",
};
export const categoryLabel = (category: Category) => t(CATEGORY_KEYS[category]);
const CATEGORY_ORDER: Category[] = ["read", "edit", "command", "plan", "ask", "memory", "other"];

export const TOOL_LABELS: Record<string, string> = {
  Read: "activity.read",
  ReadOutput: "activity.full_output",
  LS: "activity.list",
  Glob: "activity.glob",
  Grep: "activity.grep",
  Execute: "activity.command",
  Edit: "activity.edit",
  MultiEdit: "activity.multi_edit",
  Create: "activity.create",
  ApplyPatch: "activity.patch",
  TodoWrite: "activity.plan",
  AskUser: "activity.ask",
  FetchUrl: "activity.fetch",
  WebSearch: "activity.web",
  Task: "activity.task",
  Skill: "activity.skill",
  ExitSpecMode: "activity.submit_plan",
};

export const STATUS_LABELS: Record<ToolItem["status"], string> = {
  pending: "activity.preparing",
  awaiting_permission: "activity.waiting",
  running: "activity.running",
  done: "activity.done",
  error: "activity.failed",
  cancelled: "activity.cancelled",
};

/** The shared memory's tools: the engines each name an MCP tool their own way (`wittycode-memory___memory_write`,
 *  `wittycode-memory/memory_write`, `mcp__wittycode-memory__memory_write`), so it is the end of the name that counts. */
const MEMORY_LABELS: [string, string][] = [
  ["memory_search", "activity.recall"],
  ["memory_read", "activity.read_memory"],
  ["memory_write", "activity.remember"],
  ["memory_update", "activity.update"],
  ["memory_forget", "activity.forget"],
];

/** The six Fusion work-order operations show their status from the desktop catalog (3.10), not fixed text. */
function workOrderLabel(name: string, meta?: Record<string, string>): string | undefined {
  if (name === "plan_init") return t(meta?.plan_id ? "fusion.plan.replanning" : "fusion.plan.planning");
  if (name === "task_budget") return t(["0", "false", "False"].includes(meta?.is_newrun ?? "") ? "fusion.task.budget.reestimating" : "fusion.task.budget.estimating");
  const key = { task_join: "fusion.task.join", task_push: "fusion.task.push", resume: "fusion.task.resume", task_get_result: "fusion.task.get_result" }[name];
  return key ? t(key) : undefined;
}

export function toolLabel(name: string, meta?: Record<string, string>): string {
  const key = Object.hasOwn(TOOL_LABELS, name) ? TOOL_LABELS[name] : name.includes("wittycode-memory")
    ? MEMORY_LABELS.find(([tool]) => name.endsWith(tool))?.[1] : undefined;
  return key ? t(key) : workOrderLabel(name, meta) ?? name;
}

export function groupStats(block: ActivityBlock) {
  const tools = block.entries.filter((e): e is ToolItem => e.kind === "tool");
  const counts: Partial<Record<Category, number>> = {};
  for (const t of tools) counts[t.category] = (counts[t.category] ?? 0) + 1;
  const active = tools.find((t) => t.status === "running" || t.status === "awaiting_permission" || t.status === "pending");
  return {
    steps: tools.length,
    counts,
    errors: tools.filter((t) => t.status === "error").length,
    cancelled: tools.filter((t) => t.status === "cancelled").length,
    thinking: block.entries.filter((e) => e.kind === "thinking").length,
    active,
    thinkingNow: block.entries.some((e) => e.kind === "thinking" && !e.complete),
  };
}

export const stepCount = (count: number) => t(count === 1 ? "activity.step" : "activity.steps", { count });

export function groupSummary(block: ActivityBlock): string {
  const s = groupStats(block);
  const detail = CATEGORY_ORDER.filter((c) => s.counts[c]).map((c) => `${categoryLabel(c)} ${s.counts[c]}`).join(" · ");
  return [s.steps ? stepCount(s.steps) : t(s.thinking ? "activity.think" : "activity.none"), detail,
    s.errors && t("activity.failures", { count: s.errors }), s.cancelled && t("activity.cancellations", { count: s.cancelled }),
  ].filter(Boolean).join(" · ");
}

export function formatDuration(seconds: number | undefined): string {
  if (seconds === undefined || !Number.isFinite(seconds) || seconds < 0) return "—";
  if (seconds < 9.95) return t("activity.seconds", { seconds: seconds.toFixed(1) });
  const total = Math.round(seconds);
  if (total < 60) return t("activity.seconds", { seconds: total });
  if (total < 3600) return t("activity.minutes", { minutes: Math.floor(total / 60), seconds: String(total % 60).padStart(2, "0") });
  return t("activity.hours", { hours: Math.floor(total / 3600), minutes: String(Math.floor((total % 3600) / 60)).padStart(2, "0") });
}

export function turnSummary(seconds: number | undefined, steps: number | undefined): string {
  const elapsed = t("activity.elapsed", { duration: formatDuration(seconds) });
  return steps ? `${elapsed} · ${stepCount(steps)}` : elapsed;
}

/** The token figures of the status bar: 0.4K, 4K, 17.6K, 91K, 1.2M (below 100 the number itself). */
export function formatCount(v: number): string {
  const scaled = (n: number, d: number, suffix: string) => {
    const x = n / d;
    return (x < 100 ? x.toFixed(1) : x.toFixed(0)).replace(/\.0$/, "") + suffix;
  };
  if (v >= 1e6) return scaled(v, 1e6, "M");
  if (v >= 100) return scaled(v, 1e3, "K");
  return String(v);
}

/** Tokens per second: 4.2, 42.3, 428 (one decimal below 100). */
export function formatSpeed(v: number): string {
  return v >= 100 ? v.toFixed(0) : v.toFixed(1);
}

/** 25K, 872K, 1M: the figures of the context meter */
export function formatTokens(v: number): string {
  if (v >= 1_000_000 && v % 1_000_000 === 0) return `${v / 1_000_000}M`;
  if (v >= 1000) return `${Math.round(v / 1000)}K`;
  return String(v);
}

/** Every token the conversation has used: what was sent (new, cache written, cache read) and what came back. */
export function usageTotal(u: { input: number; output: number; cacheWrite: number | null; cacheRead: number }): number {
  return u.input + u.output + (u.cacheWrite ?? 0) + u.cacheRead;
}

/** Share of the input that came from the cache: Cache Read / (In + Cache Write + Cache Read). */
export function cacheHitRate(u: { input: number; cacheWrite: number | null; cacheRead: number }): number | null {
  const total = u.input + (u.cacheWrite ?? 0) + u.cacheRead;
  return total > 0 ? u.cacheRead / total : null;
}

export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

export function clip(text: string, max: number): string {
  return text.length > max ? `${text.slice(0, max - 1)}…` : text;
}

export const MARK_TEXT: Record<string, string> = {
  ready: "activity.open",
  running: "activity.running",
  attention: "activity.attention",
  dead: "activity.dead",
  opening: "activity.opening",
};
