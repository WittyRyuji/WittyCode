import { useCallback, useEffect, useMemo, useState } from "react";
import { ChevronDown, ChevronRight, FolderInput, Loader2, Undo2, X } from "lucide-react";
import { useStore } from "../store";
import { bridge } from "../bridge-instance";
import { importMessage, messageOf } from "../lib/errors";
import { Message } from "./Message";
import { formatRelative } from "../lib/time";
import { kindLabel } from "../lib/memory";
import { t } from "../lib/locale";
import type { ImportApp, ImportMemory, ImportResult, ImportSession, ImportSource } from "../../types";
import { Seg } from "./formkit";

type Tab = "memories" | "sessions";

/** Bring in what other applications keep. The memory files become notes (split by heading, previewed and ticked first), the
 *  conversations can be continued in WittyHarness. Nothing is written before the click. */
export function ImportWizard({ onClose }: { onClose: () => void }) {
  const say = useStore((s) => s.say);
  const [sources, setSources] = useState<ImportSource[] | null>(null);
  const [apps, setApps] = useState<ImportApp[]>([]);
  const [tab, setTab] = useState<Tab>("memories");
  const [memories, setMemories] = useState<ImportMemory[] | null>(null);
  const [sessions, setSessions] = useState<ImportSession[] | null>(null);
  const [ticked, setTicked] = useState<Set<string>>(new Set());
  const [open, setOpen] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<ImportResult | null>(null);

  useEffect(() => {
    let alive = true;
    bridge.importer
      .scan()
      .then((r) => {
        if (!alive) return;
        setSources(r.sources);
        setApps(r.sources.filter((s) => s.available).map((s) => s.app));
      })
      .catch((error) => {
        if (!alive) return;
        setSources([]);
        say(messageOf(error));
      });
    return () => {
      alive = false;
    };
  }, []);

  const key = apps.join(",");
  useEffect(() => {
    if (!sources || apps.length === 0) {
      setMemories(sources ? [] : null);
      return;
    }
    let alive = true;
    setMemories(null);
    bridge.importer
      .memories(apps)
      .then((r) => {
        if (!alive) return;
        setMemories(r.items);
        setTicked((t) => new Set([...[...t].filter((k) => !k.startsWith("im:")), ...r.items.filter((m) => !m.exists).map((m) => `im:${m.key}`)]));
      })
      .catch((error) => {
        if (!alive) return;
        setMemories([]);
        say(messageOf(error));
      });
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sources, key]);

  useEffect(() => {
    if (tab !== "sessions" || !sources) return;
    if (apps.length === 0) return setSessions([]);
    let alive = true;
    setSessions(null);
    bridge.importer
      .sessions(apps)
      .then((r) => alive && setSessions(r.items))
      .catch((error) => {
        if (!alive) return;
        setSessions([]);
        say(messageOf(error));
      });
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab, sources, key]);

  const toggle = useCallback((id: string, on?: boolean) => {
    setTicked((t) => {
      const next = new Set(t);
      if (on ?? !next.has(id)) next.add(id);
      else next.delete(id);
      return next;
    });
  }, []);

  const pickedNotes = useMemo(() => (memories ?? []).filter((m) => ticked.has(`im:${m.key}`)), [memories, ticked]);
  const pickedSessions = useMemo(() => (sessions ?? []).filter((s) => ticked.has(`is:${s.key}`)), [sessions, ticked]);

  const commit = async () => {
    if (busy || (pickedNotes.length === 0 && pickedSessions.length === 0)) return;
    setBusy(true);
    try {
      const r = await bridge.importer.commit(
        pickedNotes.map((m) => m.key),
        pickedSessions.map((s) => s.key),
      );
      useStore.getState().setMemoryState(r);
      setDone(r);
      setTicked(new Set());
      const [m, s] = await Promise.all([bridge.importer.memories(apps), tab === "sessions" || pickedSessions.length ? bridge.importer.sessions(apps) : Promise.resolve(null)]);
      setMemories(m.items);
      if (s) setSessions(s.items);
    } catch (error) {
      say(messageOf(error));
    } finally {
      setBusy(false);
    }
  };

  const undo = async () => {
    if (!done || done.notes.length === 0) return;
    try {
      const r = await bridge.importer.undo(done.notes.map((n) => n.id));
      useStore.getState().setMemoryState(r);
      const kept = done.notes.length - r.forgotten;
      say(t("import.undone", { count: r.forgotten, kept: kept ? t("import.kept", { count: kept }) : "" }));
      setDone({ ...done, notes: [] });
      setMemories((await bridge.importer.memories(apps)).items);
    } catch (error) {
      say(messageOf(error));
    }
  };

  const byApp = (list: ImportMemory[] | ImportSession[]) => apps.map((app) => ({ app, items: (list as { app: ImportApp }[]).filter((i) => i.app === app) })).filter((g) => g.items.length > 0);
  const label = (app: ImportApp) => sources?.find((s) => s.app === app)?.label ?? app;
  const total = pickedNotes.length + pickedSessions.length;

  return (
    <section className="imp" aria-label={t("import.title")}>
      <header className="imp-head">
        <h3>
          <FolderInput size={14} /> {t("import.title")}
        </h3>
        <button type="button" className="icon-btn sm" title={t("common.close")} aria-label={t("import.close")} onClick={onClose}>
          <X size={15} />
        </button>
      </header>
      {!sources && (
        <div className="imp-wait">
          <Loader2 size={14} className="spin" /> {t("import.looking")}
        </div>
      )}
      {sources && (
        <>
          <div className="imp-sources">
            {sources.map((s) => (
              <label key={s.app} className={`imp-source${s.available ? "" : " off"}`} title={s.error ?? (s.available ? "" : t("import.absent"))}>
                <input type="checkbox" disabled={!s.available} checked={apps.includes(s.app)} onChange={(e) => setApps((a) => (e.target.checked ? sources.filter((x) => x.available && (x.app === s.app || a.includes(x.app))).map((x) => x.app) : a.filter((x) => x !== s.app)))} />
                <b>{s.label}</b>
                <span className="imp-count">{s.available ? t("import.totals", { notes: s.memories, sessions: s.sessions }) : s.error ? t("import.unreadable") : t("import.missing")}</span>
              </label>
            ))}
          </div>
          {sources.map((s) => s.error && <div key={s.app} className="connection-error">
            {s.label} · <Message value={importMessage(s, s.error)} />
          </div>)}
          <div className="imp-tabs">
            <Seg<Tab>
              value={tab}
              onChange={setTab}
              options={[
                { id: "memories", label: t("import.notes", { total: memories ? t("import.count", { count: memories.length }) : "" }) },
                { id: "sessions", label: t("import.sessions", { total: sessions ? t("import.count", { count: sessions.length }) : "" }) },
              ]}
            />
            <span className="imp-help">{tab === "memories" ? t("import.notes_help") : t("import.session_help")}</span>
          </div>
          {tab === "memories" && (
            <div className="imp-list">
              {memories === null && (
                <div className="imp-wait">
                  <Loader2 size={14} className="spin" /> {t("import.reading")}
                </div>
              )}
              {memories && memories.length === 0 && <div className="mem-empty">{t("import.no_notes")}{apps.length === 0 ? t("import.choose") : t("import.no_files")}</div>}
              {memories &&
                byApp(memories).map((g) => (
                  <div key={g.app} className="imp-group">
                    <div className="imp-group-head">
                      <b>{label(g.app)}</b>
                      <button type="button" className="mem-link" onClick={() => (g.items as ImportMemory[]).forEach((m) => toggle(`im:${m.key}`, !m.exists))}>
                        {t("import.select")}
                      </button>
                      <button type="button" className="mem-link" onClick={() => (g.items as ImportMemory[]).forEach((m) => toggle(`im:${m.key}`, false))}>
                        {t("import.clear")}
                      </button>
                    </div>
                    <ul className="imp-items">
                      {(g.items as ImportMemory[]).map((m) => (
                        <li key={m.key} className={`imp-item${m.exists ? " has" : ""}`}>
                          <div className="imp-row">
                            <input type="checkbox" aria-label={t("import.note", { title: m.title })} checked={ticked.has(`im:${m.key}`)} onChange={() => toggle(`im:${m.key}`)} />
                            <button type="button" className="imp-main" aria-expanded={open === m.key} onClick={() => setOpen(open === m.key ? null : m.key)}>
                              {open === m.key ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                              <span className={`mem-kind k-${m.kind}`}>{kindLabel(m.kind)}</span>
                              <span className="mem-title">{m.title}</span>
                              <span className="mem-scope">{m.scope === "global" ? t("memory.all_projects") : m.projectName || t("memory.project")}</span>
                              {m.exists && <span className="mem-tag">{t("import.exists")}</span>}
                            </button>
                          </div>
                          <div className="mem-meta imp-origin">{m.origin}</div>
                          {open === m.key && <div className="mem-text selectable imp-text">{m.text}</div>}
                        </li>
                      ))}
                    </ul>
                  </div>
                ))}
            </div>
          )}
          {tab === "sessions" && (
            <div className="imp-list">
              {sessions === null && (
                <div className="imp-wait">
                  <Loader2 size={14} className="spin" /> {t("import.listing")}
                </div>
              )}
              {sessions && sessions.length === 0 && <div className="mem-empty">{t("import.no_sessions")}</div>}
              {sessions &&
                byApp(sessions).map((g) => (
                  <div key={g.app} className="imp-group">
                    <div className="imp-group-head">
                      <b>{label(g.app)}</b>
                      <span className="imp-count">{g.items.length} {t("import.newest")}</span>
                    </div>
                    <ul className="imp-items">
                      {(g.items as ImportSession[]).map((s) => (
                        <li key={s.key} className="imp-item">
                          <label className="imp-row">
                            <input type="checkbox" aria-label={t("import.session", { title: s.title })} checked={ticked.has(`is:${s.key}`)} onChange={() => toggle(`is:${s.key}`)} />
                            <span className="mem-title">{s.title || t("common.untitled")}</span>
                            <span className="mem-scope">{s.projectName || "—"}</span>
                            <span className="mem-scope">{t("import.messages", { count: s.messages })}</span>
                            <span className="mem-when">{formatRelative(s.updated)}</span>
                            {s.imported && <span className="mem-tag">{t("import.imported")}</span>}
                          </label>
                        </li>
                      ))}
                    </ul>
                  </div>
                ))}
            </div>
          )}
          {done && (
            <div className="imp-done" role="status">
              <div>
                {t("import.done", { notes: done.notes.length, sessions: done.sessions.length,
                  skipped: done.skipped.length ? t("import.skipped", { count: done.skipped.length }) : "" })}
                {done.sessions.length > 0 && t("import.session_done")}
              </div>
              {done.skipped.map((s) => <div className="mem-meta" key={s.key}>
                {s.title} · <Message value={importMessage(s, s.reason)} />
              </div>)}
              {done.notes.length > 0 && (
                <button type="button" className="btn small" onClick={() => void undo()}>
                  <Undo2 size={13} />
                  {t("import.undo")}
                </button>
              )}
            </div>
          )}
          <div className="row-btns imp-foot">
            <button type="button" className="btn primary" disabled={busy || total === 0} onClick={() => void commit()}>
              {busy ? t("import.busy") : total === 0 ? t("import.submit") : t("import.selected", { notes: pickedNotes.length, sessions: pickedSessions.length })}
            </button>
            <button type="button" className="btn" onClick={onClose}>
              {t("common.close")}
            </button>
          </div>
        </>
      )}
    </section>
  );
}
