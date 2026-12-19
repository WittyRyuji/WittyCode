import { t } from "../lib/locale";
import { useCallback, useEffect, useRef, useState } from "react";
import { FolderInput, Pencil, Plus, RotateCcw, Search, Undo2 } from "lucide-react";
import { useStore } from "../store";
import { bridge } from "../bridge-instance";
import { messageOf } from "../lib/errors";
import { formatRelative } from "../lib/time";
import { KINDS, changeVerb, engineName, isUnseen, kindLabel, parseTags, samePath, scopeLabel, sourceLine, whoConversation, whoName } from "../lib/memory";
import type { DisplayMessage, MemoryChange, MemoryEntry, MemoryKind, MemoryReview, MemoryReviewItem, MemoryReviewSummary, MemoryScope, MemoryState } from "../../types";
import { memoryEngines, ownEngine, runtimeEngine } from "../lib/sources";
import type { MemoryFilter, ReviewEdit } from "../../protocol";
import { Field, Select, Seg, Stack, Switch, TextInput } from "./formkit";
import { ImportWizard } from "./ImportWizard";
import { MemoryStarMap } from "./MemoryStarMap";
import type { MenuItem } from "./ui";

const engineChoices = () => memoryEngines().sort((a, b) => Number(b === ownEngine()) - Number(a === ownEngine()));
const MAX_TITLE = 80;
const MAX_TEXT = 2000;
const RECENT_SHOWN = 5;

const say = (text: DisplayMessage) => useStore.getState().say(text);

/** One call to the memory: the state it answers with goes to the store (the badge), a failure to the status bar. */
async function run<T extends MemoryState>(call: Promise<T>, done?: (result: T) => string): Promise<T | null> {
  try {
    const result = await call;
    useStore.getState().setMemoryState(result);
    if (done) say(done(result));
    return result;
  } catch (error) {
    say(messageOf(error));
    return null;
  }
}

/** The conversation a note came from: the open tab when there is one, the saved row otherwise. */
function openConversation(rowId: string): void {
  const st = useStore.getState();
  if (st.sessions[rowId]) {
    st.openSettings(null);
    return st.openSaved(rowId);
  }
  const native = rowId.replace(/^(cx|dv):/, "");
  const open = Object.values(st.sessions).find((s) => s.mark !== undefined && (s.id === rowId || s.nativeId === native));
  if (!open) return st.say(t("memory.missing"));
  st.openSettings(null);
  st.select(open.id);
}

// ------------------------------------------------------------------------------------------------- the switches

function Switches() {
  const enabled = useStore((s) => s.memoryEnabled);
  const engines = useStore((s) => s.memoryEngines);
  const recall = useStore((s) => s.memoryRecall);
  const setEnabled = useStore((s) => s.setMemoryEnabled);
  const setRecall = useStore((s) => s.setMemoryRecall);
  const capture = useStore((s) => s.memoryCapture);
  const curate = useStore((s) => s.memoryCurate);
  const setCapture = useStore((s) => s.setMemoryCapture);
  const setCurate = useStore((s) => s.setMemoryCurate);
  const setEngines = useStore((s) => s.setMemoryEngines);
  return (
    <>
      <Field label={t("memory.shared")} hint={t("memory.shared_hint")}>
        <Switch on={enabled} onChange={setEnabled} label={t("memory.shared")} />
      </Field>
      {enabled && (
        <Field label={t("memory.engines")} hint={t("memory.engine_hint")}>
          <div className="mem-engines">
            {engineChoices().map((engine) => (
              <label key={engine} className="mem-engine">
                <Switch on={engines.includes(engine)} onChange={(on) => setEngines(engineChoices().filter((e) => (e === engine ? on : engines.includes(e))))} label={t("memory.share", { name: engineName(engine) })} />
                {engineName(engine)}
              </label>
            ))}
          </div>
        </Field>
      )}
      {enabled && (
        <Field label={t("memory.recall")} hint={t("memory.recall_hint")}>
          <Switch on={recall} onChange={setRecall} label={t("memory.recall")} />
        </Field>
      )}
      {enabled && (
        <Field label={t("memory.capture")} hint={t("memory.capture_hint")}>
          <Switch on={capture} onChange={setCapture} label={t("memory.capture_label")} />
        </Field>
      )}
      {enabled && (
        <Field label={t("memory.curate")} hint={t("memory.curate_hint")}>
          <Switch on={curate} onChange={setCurate} label={t("memory.curate")} />
        </Field>
      )}
      {!enabled && <p className="page-note">{t("memory.off")}</p>}
    </>
  );
}

// ------------------------------------------------------------------------------- the weekly review of what the application wrote

/** A note of the review as the note editor takes it. */
function asEntry(item: MemoryReviewItem, edit?: ReviewEdit): MemoryEntry {
  const who = { kind: "agent", engine: item.engine } as const;
  return {
    id: item.id,
    title: edit?.title ?? item.title,
    text: edit?.text ?? item.text,
    scope: edit?.scope ?? item.scope,
    project: item.project,
    projectName: item.projectName,
    kind: edit?.kind ?? item.kind,
    tags: edit?.tags ?? item.tags,
    created: item.at,
    updated: item.at,
    status: "active",
    rev: 1,
    source: who,
    editor: who,
  };
}

const dayOf = (ms: number) => {
  const d = new Date(ms);
  return t("memory.date", { month: d.getMonth() + 1, day: d.getDate() });
};

/** The notes the application wrote by itself since the last review. They are in the memory already; the user looks at them
 *  once, in one go: what is ticked stays, the rest is forgotten, and the choice teaches the filter what to write next. */
function WeeklyReview() {
  const latest = useStore((s) => s.memory.latest);
  const waiting = useStore((s) => s.memory.pending);
  const [review, setReview] = useState<MemoryReview | null>(null);
  const [asked, setAsked] = useState(false);
  const [later, setLater] = useState(false);
  const [kept, setKept] = useState<Record<string, boolean>>({});
  const [edits, setEdits] = useState<Record<string, ReviewEdit>>({});
  const [editId, setEditId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<MemoryReviewSummary | null>(null);
  useEffect(() => {
    let alive = true;
    bridge.memory
      .review()
      .then((r) => {
        if (!alive) return;
        setReview(r);
        // (what the user already ticked or cleared stays; a note seen for the first time starts as the filter suggests)
        setKept((was) => Object.fromEntries(r.items.map((i) => [i.id, was[i.id] ?? i.suggestKeep])));
      })
      .catch((error) => {
        if (alive) say(messageOf(error));
      });
    return () => {
      alive = false;
    };
  }, [waiting, latest]);
  if (!review || (review.pending === 0 && !done)) return null;
  const open = review.pending > 0 && (asked || (review.due && !later));
  const ticked = review.items.filter((i) => kept[i.id]);
  const rest = review.items.length - ticked.length;
  const apply = async () => {
    if (busy) return;
    setBusy(true);
    try {
      const keep = ticked.map((i) => i.id);
      const wanted = Object.fromEntries(keep.filter((id) => edits[id]).map((id) => [id, edits[id]!]));
      const r = await run(bridge.memory.reviewApply({ keep, drop: review.items.filter((i) => !kept[i.id]).map((i) => i.id), edits: wanted }));
      if (!r) return;
      setDone(r);
      setEdits({});
      setEditId(null);
      setAsked(false);
      setReview(null);
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="mem-sec" aria-label={t("memory.review")}>
      <header className="mem-head">
        <h3>
          {t("memory.review")} {review.pending > 0 && <span className="mem-new">{t("memory.count", { count: review.pending })}</span>}
        </h3>
        {review.pending > 0 && !open && (
          <button type="button" className="btn small" onClick={() => setAsked(true)}>
            {review.due ? t("memory.review_now") : t("memory.early")}
          </button>
        )}
      </header>
      {done && (
        <p className="mem-lead" role="status">
          {t("memory.reviewed", { kept: done.kept, dropped: done.dropped, choices: done.labels,
            extra: done.autoDropped + done.autoKept > 0 ? t("memory.auto", { dropped: done.autoDropped, kept: done.autoKept }) : "" })}
        </p>
      )}
      {review.pending > 0 && !open && (
        <p className="mem-lead">
          {t("memory.week", { count: review.pending })}{review.due ? t("memory.due") : review.next ? t("memory.next", { date: dayOf(review.next) }) : ""}
        </p>
      )}
      {open && (
        <>
          <p className="mem-lead">
            {t("memory.instructions")}
            {review.labels > 0 ? t("memory.trained", { count: review.labels }) : t("memory.first")}
            {review.total > review.items.length && t("memory.batch", { count: review.items.length, remaining: review.total - review.items.length })}
            {review.skipped > 0 && t("memory.skipped", { count: review.skipped })}
          </p>
          <ul className="mem-sugs">
            {review.items.map((item) => {
              const edit = edits[item.id];
              const on = !!kept[item.id];
              return (
                <li key={item.id} className={`mem-sug mem-rev${on ? "" : " dropped"}`}>
                  {editId === item.id ? (
                    <NoteEditor
                      initial={asEntry(item, edit)}
                      saveLabel={t("memory.save_changes")}
                      onSave={async (values) => {
                        setEdits((was) => ({ ...was, [item.id]: { title: values.title.trim(), text: values.text.trim(), kind: values.kind, scope: values.scope, tags: parseTags(values.tags) } }));
                        setKept((was) => ({ ...was, [item.id]: true }));
                        setEditId(null);
                        return true;
                      }}
                      onCancel={() => setEditId(null)}
                    />
                  ) : (
                    <div className="mem-rev-row">
                      <Switch on={on} onChange={(v) => setKept((was) => ({ ...was, [item.id]: v }))} label={t("memory.keep", { title: edit?.title ?? item.title })} />
                      <div className="mem-rev-body">
                        <div className="mem-sug-head">
                          <span className={`mem-kind k-${edit?.kind ?? item.kind}`}>{kindLabel(edit?.kind ?? item.kind)}</span>
                          <span className="mem-title">{edit?.title ?? item.title}</span>
                          <span className="mem-scope">{(edit?.scope ?? item.scope) === "global" ? t("memory.all_projects") : item.projectName || t("memory.project")}</span>
                        </div>
                        <div className="mem-text selectable">{edit?.text ?? item.text}</div>
                        <div className="mem-meta">
                          {engineName(item.engine)}
                          {item.conversation && (
                            <>
                              {t("memory.conversation")}
                              {item.row ? (
                                <button type="button" className="mem-link" onClick={() => openConversation(item.row)}>
                                  {item.conversation}
                                </button>
                              ) : (
                                item.conversation
                              )}
                            </>
                          )}
                          {" · "}
                          {formatRelative(item.at)}
                          {item.why && ` · ${item.why}`}
                          {" · "}
                          <span className="mem-score" title={item.explain.length ? t("memory.compare", { reasons: item.explain.join(t("common.list_separator")) }) : t("memory.no_comparison")}>
                            {t("memory.confidence")} {Math.round(item.score * 100)}%
                          </span>
                          {edit && t("memory.edited")}
                        </div>
                      </div>
                      <button type="button" className="btn small" onClick={() => setEditId(item.id)}>
                        <Pencil size={13} />
                        {t("memory.revise")}
                      </button>
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
          <div className="row-btns mem-rev-foot">
            <button type="button" className="btn primary" disabled={busy || editId !== null} onClick={() => void apply()}>
              {t("memory.confirm", { count: ticked.length, drop: rest > 0 ? t("memory.drop", { count: rest }) : "" })}
            </button>
            <button type="button" className="btn" disabled={busy || rest === 0} onClick={() => setKept(Object.fromEntries(review.items.map((i) => [i.id, true])))}>
              {t("memory.keep_all")}
            </button>
            <button
              type="button"
              className="btn"
              disabled={busy}
              onClick={() => {
                setAsked(false);
                setLater(true);
              }}
            >
              {t("memory.later")}
            </button>
          </div>
        </>
      )}
    </section>
  );
}

// ------------------------------------------------------------------------------------------ what agents wrote lately

function Recent() {
  const latest = useStore((s) => s.memory.latest);
  const seen = useStore((s) => s.memory.seen);
  const unseen = useStore((s) => s.memory.unseen);
  const [changes, setChanges] = useState<MemoryChange[] | null>(null);
  const [all, setAll] = useState(false);
  useEffect(() => {
    let alive = true;
    bridge.memory
      .changes()
      .then((r) => alive && setChanges(r.changes))
      .catch((error) => {
        if (!alive) return;
        setChanges([]);
        say(messageOf(error));
      });
    return () => {
      alive = false;
    };
  }, [latest]);
  const shown = changes ? (all ? changes : changes.slice(0, RECENT_SHOWN)) : [];
  return (
    <section className="mem-sec" aria-label={t("memory.recent")}>
      <header className="mem-head">
        <h3>
          {t("memory.recent")} {unseen > 0 && <span className="mem-new">{t("sidebar.unseen", { count: unseen })}</span>}
        </h3>
        <button type="button" className="btn small" disabled={unseen === 0} onClick={() => void run(bridge.memory.markSeen())}>
          {t("memory.mark_seen")}
        </button>
      </header>
      {!shown.length && <div className="mem-empty">{changes === null ? t("file.reading") : t("memory.no_changes")}</div>}
      <ul className="mem-changes">
        {shown.map((c) => {
          const conversation = whoConversation(c.by);
          return (
            <li key={c.seq} className={`mem-change${isUnseen(c, seen) ? " new" : ""}`}>
              <div className="mem-change-main">
                <div className="mem-change-line">
                  <b>{whoName(c.by)}</b> {changeVerb(c.op)}{t("memory.change_title", { title: c.title || t("memory.gone") })}
                </div>
                <div className="mem-meta">
                  {c.scope === "global" ? t("memory.global") : c.projectName || (c.scope ? t("memory.project") : "")}
                  {c.scope ? " · " : ""}
                  {formatRelative(c.at)}
                  {conversation && (
                    <>
                      {t("memory.conversation")}
                      <button type="button" className="mem-link" onClick={() => openConversation(conversation.rowId)}>
                        {conversation.title || t("common.untitled")}
                      </button>
                    </>
                  )}
                </div>
              </div>
              <button
                type="button"
                className="btn small"
                title={t("memory.undo_change")}
                onClick={() => void run(bridge.memory.undo(c.seq), () => t("memory.undone", { author: whoName(c.by), action: changeVerb(c.op), title: c.title }))}
              >
                <Undo2 size={13} />
                {t("memory.undo")}
              </button>
            </li>
          );
        })}
      </ul>
      {changes && changes.length > RECENT_SHOWN && (
        <button type="button" className="mem-more" onClick={() => setAll((v) => !v)}>
          {all ? t("common.collapse") : t("memory.show_all", { count: changes.length })}
        </button>
      )}
    </section>
  );
}

// ------------------------------------------------------------------------------------------------------- the editor

interface Values {
  title: string;
  text: string;
  kind: MemoryKind;
  scope: MemoryScope;
  project: string;
  tags: string;
}

function NoteEditor({ initial, saveLabel, onSave, onCancel }: { initial?: MemoryEntry; saveLabel?: string; onSave: (values: Values) => Promise<boolean>; onCancel: () => void }) {
  const projects = useStore((s) => s.projects);
  const here = useStore((s) => s.sessions[s.currentId ?? ""]?.projectId ?? "");
  const [v, setV] = useState<Values>(() => {
    if (initial) {
      const own = projects.find((p) => samePath(p.id, initial.project));
      return { title: initial.title, text: initial.text, kind: initial.kind, scope: initial.scope, project: own?.id ?? initial.project, tags: initial.tags.join(", ") };
    }
    const first = here || projects[0]?.id || "";
    return { title: "", text: "", kind: "fact", scope: first ? "project" : "global", project: first, tags: "" };
  });
  const [busy, setBusy] = useState(false);
  const set = (patch: Partial<Values>) => setV((x) => ({ ...x, ...patch }));
  const titleError = v.title.length > MAX_TITLE ? t("memory.title_long", { count: v.title.length, max: MAX_TITLE }) : undefined;
  const textError = v.text.length > MAX_TEXT ? t("memory.text_long", { count: v.text.length, max: MAX_TEXT }) : undefined;
  const ready = !!v.title.trim() && !!v.text.trim() && !titleError && !textError && (v.scope === "global" || !!v.project);
  const submit = async () => {
    if (!ready || busy) return;
    setBusy(true);
    try {
      await onSave(v);
    } finally {
      setBusy(false);
    }
  };
  const projectName = projects.find((p) => p.id === v.project)?.name ?? (v.project ? (initial?.projectName ?? v.project) : t("memory.pick_project"));
  const projectItems: MenuItem[] = projects.map((p) => ({ id: p.id, label: p.name, description: p.path, checked: p.id === v.project, onSelect: () => set({ project: p.id }) }));
  return (
    <div
      className="mem-editor"
      onKeyDown={(e) => {
        if (e.key === "Escape") {
          e.stopPropagation();
          onCancel();
        } else if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) void submit();
      }}
    >
      <Stack label={t("memory.title")} error={titleError} hint={t("memory.summary", { max: MAX_TITLE })}>
        <TextInput value={v.title} onChange={(title) => set({ title })} label={t("memory.title")} invalid={!!titleError} autoFocus />
      </Stack>
      <Stack label={t("memory.content")} error={textError} hint={t("memory.hint", { count: v.text.length, max: MAX_TEXT })}>
        <textarea className={`textin area selectable${textError ? " invalid" : ""}`} rows={5} value={v.text} aria-label={t("memory.content")} spellCheck={false} onChange={(e) => set({ text: e.target.value })} />
      </Stack>
      <div className="pe-row">
        <Stack label={t("memory.type")}>
          <Seg<MemoryKind> value={v.kind} onChange={(kind) => set({ kind })} options={KINDS.map((k) => ({ id: k.id, label: k.label }))} />
        </Stack>
        <Stack label={t("memory.scope")}>
          <Seg<MemoryScope>
            value={v.scope}
            onChange={(scope) => set({ scope, ...(scope === "project" && !v.project ? { project: here || projects[0]?.id || "" } : {}) })}
            options={[
              { id: "project", label: t("memory.current") },
              { id: "global", label: t("memory.all_projects") },
            ]}
          />
        </Stack>
        {v.scope === "project" && (
          <Stack label={t("memory.project")}>
            <Select value={projectName} items={projectItems} minWidth={240} disabled={projects.length === 0} />
          </Stack>
        )}
      </div>
      <Stack label={t("memory.tags_optional")} hint={t("memory.tag_hint")}>
        <TextInput value={v.tags} onChange={(tags) => set({ tags })} label={t("memory.tags")} />
      </Stack>
      <div className="row-btns">
        <button type="button" className="btn primary" disabled={!ready || busy} onClick={() => void submit()}>
          {saveLabel ?? (initial ? t("common.save") : t("memory.add"))}
        </button>
        <button type="button" className="btn" onClick={onCancel}>
          {t("common.cancel")}
        </button>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------------------------------------------ the notes

function NoteRow({ entry, open, editing, onToggle, onEdit, onEdited }: { entry: MemoryEntry; open: boolean; editing: boolean; onToggle: () => void; onEdit: (on: boolean) => void; onEdited: () => void }) {
  const conversation = whoConversation(entry.source);
  const forgotten = entry.status === "forgotten";
  const save = async (v: Values): Promise<boolean> => {
    const projectChanged = v.scope === "project" && !samePath(v.project, entry.project);
    const tags = parseTags(v.tags);
    const r = await run(
      bridge.memory.update({
        id: entry.id,
        ...(v.title.trim() !== entry.title ? { title: v.title.trim() } : {}),
        ...(v.text.trim() !== entry.text ? { text: v.text.trim() } : {}),
        ...(v.kind !== entry.kind ? { kind: v.kind } : {}),
        ...(tags.join("\n") !== entry.tags.join("\n") ? { tags } : {}),
        ...(v.scope !== entry.scope || projectChanged ? { scope: v.scope, ...(v.scope === "project" ? { project: v.project } : {}) } : {}),
      }),
      () => t("memory.saved", { title: v.title.trim() }),
    );
    if (r) onEdited();
    return !!r;
  };
  return (
    <li className={`mem-note${open ? " open" : ""}${forgotten ? " forgotten" : ""}`} data-id={entry.id}>
      <button type="button" className="mem-note-head" aria-expanded={open} onClick={onToggle}>
        <span className={`mem-kind k-${entry.kind}`}>{kindLabel(entry.kind)}</span>
        <span className="mem-title">{entry.title}</span>
        {forgotten && <span className="mem-tag">{t("memory.forgotten")}</span>}
        <span className="mem-scope">{scopeLabel(entry)}</span>
        <span className="mem-when">{formatRelative(entry.updated)}</span>
      </button>
      {open && !editing && (
        <div className="mem-note-body">
          <div className="mem-text selectable">{entry.text}</div>
          {entry.tags.length > 0 && (
            <div className="mem-tags">
              {entry.tags.map((t) => (
                <span key={t} className="mem-tag">
                  {t}
                </span>
              ))}
            </div>
          )}
          <div className="mem-meta">
            {sourceLine(entry)}
            {conversation && (
              <>
                {t("memory.conversation")}
                <button type="button" className="mem-link" onClick={() => openConversation(conversation.rowId)}>
                  {conversation.title || t("common.untitled")}
                </button>
              </>
            )}
            {" · "}
            {formatRelative(entry.created)}
          </div>
          <div className="row-btns">
            {forgotten ? (
              <button type="button" className="btn small" onClick={() => void run(bridge.memory.restore(entry.id), () => t("memory.restored", { title: entry.title }))}>
                <RotateCcw size={13} />
                {t("memory.restore")}
              </button>
            ) : (
              <>
                <button type="button" className="btn small" onClick={() => onEdit(true)}>
                  <Pencil size={13} />
                  {t("common.edit")}
                </button>
                <button type="button" className="btn small danger" onClick={() => void run(bridge.memory.forget(entry.id), () => t("memory.forgot", { title: entry.title }))}>
                  {t("memory.forget")}
                </button>
              </>
            )}
          </div>
        </div>
      )}
      {open && editing && (
        <div className="mem-note-body">
          <NoteEditor initial={entry} onSave={save} onCancel={() => onEdit(false)} />
        </div>
      )}
    </li>
  );
}

function Notes({ onImport }: { onImport: () => void }) {
  const latest = useStore((s) => s.memory.latest);
  const [query, setQuery] = useState("");
  const [typed, setTyped] = useState("");
  const [scope, setScope] = useState<"all" | MemoryScope>("all");
  const [kind, setKind] = useState<"all" | MemoryKind>("all");
  const [engine, setEngine] = useState("all");
  const [withForgotten, setWithForgotten] = useState(false);
  const [view, setView] = useState<"list" | "map">("list");
  const [data, setData] = useState<{ entries: MemoryEntry[]; counts: Record<string, number> } | null>(null);
  const [creating, setCreating] = useState(false);
  const [openId, setOpenId] = useState<string | null>(null);
  const [editId, setEditId] = useState<string | null>(null);
  const ticket = useRef(0);

  useEffect(() => {
    const timer = window.setTimeout(() => setQuery(typed.trim()), 200);
    return () => window.clearTimeout(timer);
  }, [typed]);

  useEffect(() => {
    const mine = ++ticket.current;
    const filter: MemoryFilter = {
      status: withForgotten ? "all" : "active",
      ...(query ? { query } : {}),
      ...(scope !== "all" ? { scope } : {}),
      ...(kind !== "all" ? { kind } : {}),
      ...(engine !== "all" ? { engine } : {}),
    };
    bridge.memory
      .list(filter)
      .then((r) => {
        if (ticket.current !== mine) return;
        setData({ entries: r.entries, counts: r.counts });
        // A note that left the list (forgotten, or filtered out) does not stay open behind it.
        setOpenId((id) => (id !== null && r.entries.some((e) => e.id === id) ? id : null));
      })
      .catch((error) => {
        if (ticket.current !== mine) return;
        setData({ entries: [], counts: {} });
        say(messageOf(error));
      });
  }, [query, scope, kind, engine, withForgotten, latest]);

  const create = useCallback(async (v: Values): Promise<boolean> => {
    const r = await run(
      bridge.memory.create({ title: v.title.trim(), text: v.text.trim(), scope: v.scope, kind: v.kind, tags: parseTags(v.tags), ...(v.scope === "project" ? { project: v.project } : {}) }),
      () => t("memory.created", { title: v.title.trim() }),
    );
    if (r) {
      setCreating(false);
      setOpenId(r.entry.id);
    }
    return !!r;
  }, []);

  const kindItems: MenuItem[] = [{ id: "all", label: t("memory.all_types") }, ...KINDS.map((k) => ({ id: k.id, label: k.label, description: k.hint }))].map((k) => ({ ...k, checked: kind === k.id, onSelect: () => setKind(k.id as "all" | MemoryKind) }));
  const present = new Set((data?.entries ?? []).map((e) => (e.source.kind === "agent" ? runtimeEngine(e.source.engine) : e.source.kind === "app" ? "app" : "user")).filter(Boolean));
  if (engine !== "all") present.add(engine); // (the chosen one stays in the menu while its notes are all there is)
  const sources: { id: string; label: string }[] = [
    { id: "all", label: t("memory.all_sources") },
    { id: "user", label: t("memory.me") },
    { id: "app", label: t("memory.app") },
    ...engineChoices().map((e) => ({ id: e as string, label: engineName(e) })),
    // (what an import brought in: whatever other application the files came from)
    ...[...present].filter((id) => id !== "user" && id !== "app" && !engineChoices().some((known) => known === id)).sort().map((id) => ({ id, label: engineName(id) })),
  ];
  const sourceItems: MenuItem[] = sources.map((s) => ({ id: s.id, label: s.label, checked: engine === s.id, onSelect: () => setEngine(s.id) }));
  const active = data?.counts.active ?? 0;
  const forgotten = data?.counts.forgotten ?? 0;
  const filtering = query !== "" || scope !== "all" || kind !== "all" || engine !== "all";
  return (
    <section className="mem-sec" aria-label={t("memory.notes")}>
      <header className="mem-head">
        <h3>
          {t("memory.notes")} <span className="mem-count num">{data ? `${active}${forgotten ? t("memory.forgotten_count", { count: forgotten }) : ""}` : ""}</span>
        </h3>
        <div className="mem-head-btns">
          <Seg<"list" | "map">
            value={view}
            onChange={setView}
            options={[
              { id: "list", label: t("memory.list") },
              { id: "map", label: t("memory.map") },
            ]}
          />
          <button type="button" className="btn small" onClick={onImport}>
            <FolderInput size={13} />
            {t("memory.import")}
          </button>
          <button type="button" className="btn small" onClick={() => setCreating((v) => !v)}>
            <Plus size={13} />
            {t("memory.new")}
          </button>
        </div>
      </header>
      {creating && (
        <div className="mem-create">
          <NoteEditor onSave={create} onCancel={() => setCreating(false)} />
        </div>
      )}
      <div className="mem-tools">
        <label className="mem-search">
          <Search size={14} />
          <input className="selectable" value={typed} placeholder={t("memory.search_hint")} aria-label={t("memory.search")} spellCheck={false} onChange={(e) => setTyped(e.target.value)} />
        </label>
        <Seg<"all" | MemoryScope>
          value={scope}
          onChange={setScope}
          options={[
            { id: "all", label: t("memory.all") },
            { id: "project", label: t("memory.project") },
            { id: "global", label: t("memory.global") },
          ]}
        />
        <Select value={kind === "all" ? t("memory.all_types") : kindLabel(kind)} items={kindItems} minWidth={150} />
        <Select value={sources.find((s) => s.id === engine)?.label ?? t("memory.all_sources")} items={sourceItems} minWidth={130} />
        <label className="mem-toggle">
          <Switch on={withForgotten} onChange={setWithForgotten} label={t("memory.show_forgotten")} />
          {t("memory.show_forgotten")}
        </label>
      </div>
      {view === "map" && (
        <div className="mem-map">
          <MemoryStarMap
            entries={data?.entries ?? []}
            selectedId={openId}
            onSelect={(id) => {
              setOpenId(id);
              setEditId(null);
            }}
          />
        </div>
      )}
      {view === "list" && data && data.entries.length === 0 && (
        <div className="mem-empty">{filtering ? t("memory.no_match") : t("memory.empty")}</div>
      )}
      {(view === "list" || openId !== null) && (
        <ul className="mem-notes">
          {(view === "list" ? data?.entries : data?.entries.filter((e) => e.id === openId))?.map((entry) => (
            <NoteRow
              key={entry.id}
              entry={entry}
              open={view === "map" || openId === entry.id}
              editing={editId === entry.id}
              onToggle={() => {
                setOpenId(openId === entry.id ? null : entry.id);
                setEditId(null);
              }}
              onEdit={(on) => setEditId(on ? entry.id : null)}
              onEdited={() => setEditId(null)}
            />
          ))}
        </ul>
      )}
    </section>
  );
}

export function MemoryPage() {
  const [importing, setImporting] = useState(false);
  return (
    <>
      <Switches />
      <WeeklyReview />
      <Recent />
      {importing && <ImportWizard onClose={() => setImporting(false)} />}
      <Notes onImport={() => setImporting(true)} />
    </>
  );
}
