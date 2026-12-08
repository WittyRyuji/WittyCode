// Apply display deltas and prepend older pages without replacing a newer visible turn.
import type { Events } from "../protocol";
import type { ActivityEntry, Block, BlockUpdate, Turn, TurnHistory, TurnUpdate } from "../types";

function patchFields<T extends object>(base: T, patch: { fields?: Partial<T>; remove?: string[]; suffix?: string }, append: string): T {
  const fields = { ...base, ...patch.fields } as Record<string, unknown>;
  for (const key of patch.remove ?? []) delete fields[key];
  if (patch.suffix !== undefined) fields[append] = String(fields[append] ?? "") + patch.suffix;
  return fields as T;
}

function applyBlock(block: BlockUpdate, base: Block | undefined): Block | undefined {
  switch (block.kind) {
    case "unchanged": return base;
    case "textPatch": return base?.kind === "text" ? patchFields(base, block, "markdown") : undefined;
    case "activityPatch": {
      if (base?.kind !== "activity") return undefined;
      const entries = new Map(base.entries.map((entry) => [entry.id, entry]));
      for (const entry of block.entries) {
        if (entry.kind !== "entryPatch") entries.set(entry.id, entry);
        else {
          const old = entries.get(entry.id);
          if (old) entries.set(entry.id, patchFields<ActivityEntry>(old, entry, old.kind === "thinking" ? "text" : "output"));
        }
      }
      const list = block.order ? block.order.flatMap((id) => entries.has(id) ? [entries.get(id)!] : []) : [...entries.values()];
      return { ...base, entries: list };
    }
    default: return block;
  }
}

/** Changed turns replace the ones with the same id; new ones are appended in the order given. */
export function upsertTurns(turns: Turn[], incoming: TurnUpdate[]): Turn[] {
  if (incoming.length === 0) return turns;
  const at = new Map(turns.map((t, i) => [t.id, i]));
  const out = [...turns];
  for (const update of incoming) {
    const i = at.get(update.id);
    const delta = update.blocks.some((block) => block.kind === "unchanged" || block.kind === "textPatch" || block.kind === "activityPatch");
    const previous = delta ? new Map((i === undefined ? [] : out[i]!.blocks).map((block) => [block.id, block])) : null;
    const turn: Turn = previous ? { ...update, blocks: update.blocks.flatMap((block) => {
      const next = applyBlock(block, previous.get(block.id));
      return next ? [next] : [];
    }) } : update as Turn;
    if (i === undefined) {
      at.set(turn.id, out.length);
      out.push(turn);
    } else out[i] = turn;
  }
  return out;
}

export function mergeTurnEvent(turns: Turn[], history: TurnHistory | undefined, e: Events["turns"]) {
  if (e.history && !e.all && history?.generation !== e.history.generation) return null;
  if (e.prepend) {
    // Preserve the loaded turn and block objects (and any newer deltas) when an older page arrives.
    const loaded = new Set(turns.map((t) => t.id));
    return { turns: [...upsertTurns([], e.turns.filter((t) => !loaded.has(t.id))), ...turns], history: { ...history, ...e.history! } };
  }
  const base = e.all ? [] : e.trim ? turns.slice(e.trim) : turns;
  return { turns: upsertTurns(base, e.turns), history: e.all ? e.history : e.history ? { ...history, ...e.history } : history };
}
