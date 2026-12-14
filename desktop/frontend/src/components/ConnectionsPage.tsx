import { t } from "../lib/locale";
import { useEffect, useState } from "react";
import { LIVE } from "../mode";
import { liveCall } from "../liveBridge";
import { settingsFields } from "../../page/reducer";
import { useStore } from "../store";
import { messageOf } from "../lib/errors";
import type { DisplayMessage } from "../../types";
import { Message } from "./Message";
import type { ConnectionEntry, ConnectionPreview, ConnectionScan } from "../../protocol";
import { Switch } from "./formkit";
import { ConnectorCards } from "./ConnectorCards";
import { SkillStore } from "./SkillStore";
import { AddMcp } from "./AddMcp";
import "../styles/connections.css";

const DEMO: ConnectionEntry[] = [
  { id: "demo-skill", kind: "skill", name: "summarize-diff", source: "C:\\Users\\me\\.agents\\skills\\summarize-diff\\SKILL.md", project: "", config: { path: "C:\\Users\\me\\.agents\\skills\\summarize-diff\\SKILL.md" }, enabled: true, imported: false, changed: false },
  { id: "demo-mcp", kind: "mcp", name: "demo-tools", source: "C:\\Users\\me\\.codex\\config.toml", project: "", config: { command: "python", args: ["-m", "demo_mcp"] }, enabled: false, imported: false, changed: false },
];

export function ConnectionsPage() {
  const kinds = [["connectors", t("connections.connectors")], ["skill", "Skills"], ["plugin", t("connections.plugins")], ["hook", "Hooks"], ["mcp", "MCP"], ["marketplace", t("connections.shop")]] as const;
  const projects = useStore((s) => s.projects);
  const numberedReply = useStore((s) => s.numberedReply);
  const [projectId, setProject] = useState("");
  const [kind, setKind] = useState<typeof kinds[number][0]>("connectors");
  const [adding, setAdding] = useState(false);
  const local = kind !== "connectors" && kind !== "marketplace";
  const [scan, setScan] = useState<ConnectionScan>({ items: [], errors: [], hookEvents: [] });
  const [path, setPath] = useState("");
  const [preview, setPreview] = useState<ConnectionPreview | null>(null);
  const [confirmed, setConfirmed] = useState(false);
  const [editing, setEditing] = useState<ConnectionEntry | null>(null);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<DisplayMessage>("");
  const [result, setResult] = useState<string | string[]>("");
  const load = async () => {
    setBusy(true); setError("");
    try { setScan(LIVE ? await liveCall("connections.list", { projectId }) : { items: DEMO.map((e) => ({ ...e })), errors: [], hookEvents: ["UserPromptSubmit", "PreToolUse", "PostToolUse"] }); }
    catch (e) { setError(messageOf(e)); }
    finally { setBusy(false); }
  };
  useEffect(() => { void load(); setPreview(null); setEditing(null); setConfirmed(false); setResult(""); }, [projectId]);
  const openPreview = async (source: string) => {
    setBusy(true); setError(""); setResult(""); setConfirmed(false); setEditing(null); setPreview(null);
    try {
      setPreview(LIVE ? await liveCall("connections.preview", { path: source, projectId }) : { preview: "demo", items: DEMO.filter((e) => e.source === source), commands: DEMO.filter((e) => e.source === source && e.kind === "mcp").map((e) => ({ name: e.name, kind: e.kind, command: String(e.config.command), args: e.config.args as string[] })) });
    } catch (e) { setError(messageOf(e)); }
    finally { setBusy(false); }
  };
  const commit = async () => {
    if (!preview || !confirmed) return;
    setBusy(true); setError("");
    try {
      if (LIVE) await liveCall("connections.import", { preview: preview.preview, confirmed: true });
      else for (const e of preview.items) { const row = DEMO.find((x) => x.id === e.id); if (row) { row.enabled = true; row.imported = true; } }
      setPreview(null); setConfirmed(false); setResult("connections.imported_hint");
      await load();
    } catch (e) { setError(messageOf(e)); }
    finally { setBusy(false); }
  };
  const update = async (entry: ConnectionEntry, enabled: boolean, config?: Record<string, unknown>) => {
    const executable = entry.kind !== "skill";
    if (executable && enabled && (entry.changed || !entry.imported)) { await openPreview(entry.source); return; }
    if (executable && config !== undefined && !confirmed) {
      setEditing(entry); setDraft(JSON.stringify(entry.config, null, 2)); setConfirmed(false); setPreview(null);
      return;
    }
    setBusy(true); setError("");
    try {
      if (LIVE) await liveCall("connections.update", { id: entry.id, projectId, enabled, config, confirmed: executable && confirmed });
      else { const row = DEMO.find((e) => e.id === entry.id); if (row) Object.assign(row, { enabled, imported: true, ...(config ? { config } : {}) }); }
      setEditing(null); setConfirmed(false); await load();
    } catch (e) { setError(messageOf(e)); }
    finally { setBusy(false); }
  };
  const toggleNumberedReply = async (on: boolean) => {
    setBusy(true); setError("");
    try {
      if (LIVE) useStore.setState(settingsFields(await liveCall("settings.set", { key: "numberedReply", value: on })));
      else useStore.setState({ numberedReply: on });
    } catch (e) { setError(messageOf(e)); }
    finally { setBusy(false); }
  };
  const test = async (entry: ConnectionEntry) => {
    setBusy(true); setError(""); setResult("");
    try {
      const value = LIVE ? await liveCall("connections.test", { id: entry.id, projectId }) : { ok: true, text: "", tools: ["read", "search"] };
      if (value.ok) setResult(value.tools);
      else setError(value.text);
    }
    catch (e) { setError(messageOf(e)); }
    finally { setBusy(false); }
  };
  const entries = scan.items.filter((e) => e.kind === kind).sort((a, b) => a.name.localeCompare(b.name, "en", { sensitivity: "base" }) || a.source.localeCompare(b.source) || a.id.localeCompare(b.id));
  const builtinHooks = scan.builtinHooks ?? [];
  return (
    <div className="connections">
      <div className="connection-tabs" role="tablist" aria-label={t("connections.contents")}>{kinds.map(([id, label]) => <button type="button" role="tab" data-kind={id} aria-selected={id === kind} key={id} onClick={() => { setKind(id); setAdding(false); setPreview(null); setEditing(null); setConfirmed(false); setResult(""); }}>{label}{id !== "marketplace" && <span className="num">{id === "connectors" ? 2 : scan.items.filter((e) => e.kind === id).length + (id === "hook" ? builtinHooks.length : 0) + (id === "skill" ? 1 : 0)}</span>}</button>)}</div>
      {kind === "connectors" && <ConnectorCards />}
      {kind === "marketplace" && <SkillStore onInstalled={() => void load()} />}
      {local && <>
      <div className="connection-toolbar"><label>{t("connections.scope")} <select className="selectbox" aria-label={t("connections.scope_label")} disabled={busy} value={projectId} onChange={(e) => setProject(e.target.value)}><option value="">{t("connections.global")}</option>{projects.map((p) => <option key={p.id} value={p.path}>{p.name}</option>)}</select></label><button type="button" className="btn small" onClick={() => void load()} disabled={busy}>{t("connections.refresh")}</button></div>
      {kind === "mcp" && <div className="row-btns"><button type="button" className="btn primary" disabled={busy || adding} onClick={() => { setAdding(true); setEditing(null); setPreview(null); }}>{t("connections.add")}</button></div>}
      {adding && <AddMcp projectId={projectId} onDone={() => { setAdding(false); setResult("connections.added"); void load(); }} onCancel={() => setAdding(false)} />}
      <div className="connection-import"><input className="textin selectable" aria-label={t("connections.path")} placeholder={t("connections.path_hint")} value={path} onChange={(e) => setPath(e.target.value)} /><button type="button" className="btn" onClick={() => void openPreview(path)} disabled={busy || !path.trim()}>{t("connections.preview")}</button></div>
      {error && <p className="connection-error" role="alert"><Message value={error} /></p>}
      {result && <p className="connection-result" role="status">{typeof result === "string" ? t(result) : <>{t(LIVE ? "mcp.connected" : "connections.demo", { count: result.length })}{result.length ? `: ${result.join(t("common.list_separator"))}` : ""}</>}</p>}
      {scan.errors.length > 0 && <details className="connection-issues"><summary>{t("connections.warnings")} {scan.errors.length}</summary><p>{t("connections.warning_detail")}</p>{scan.errors.map((e) => <p className="connection-issue" key={`${e.source}\n${e.text}`}><span className="connection-source selectable">{e.source}</span><span><Message value={e.error ?? e.text} /></span></p>)}</details>}
      {preview && <section className="connection-preview"><h4>{t("connections.confirm")} {preview.items.length} {t("connections.items")}</h4><ul>{preview.items.map((e) => <li key={e.id}>{e.kind} · {e.name}</li>)}</ul>{preview.commands.length > 0 && <><p>{t("connections.commands")}</p><pre className="out selectable">{preview.commands.map((c) => `${c.kind} · ${c.name}\n${c.command} ${c.args.map((a) => JSON.stringify(a)).join(" ")}`).join("\n\n")}</pre></>}<label className="connection-consent"><input type="checkbox" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} />{t("connections.trust")}</label><div className="row-btns"><button type="button" className="btn primary" disabled={busy || !confirmed} onClick={() => void commit()}>{t("connections.commit")}</button><button type="button" className="btn" onClick={() => setPreview(null)}>{t("common.cancel")}</button></div></section>}
      {editing && <section className="connection-editor"><h4>{t("connections.config")} {editing.name}</h4><p className="field-hint">{t("connections.destination")} <code>{"${" + t("connections.reference") + "}"}</code></p><textarea className="textin selectable" aria-label={t("connections.json")} rows={9} value={draft} onChange={(e) => setDraft(e.target.value)} />{editing.kind !== "skill" && <label className="connection-consent"><input type="checkbox" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} />{t("connections.allow")}</label>}<div className="row-btns"><button type="button" className="btn primary" disabled={busy || (editing.kind !== "skill" && !confirmed)} onClick={() => { try { const value: unknown = JSON.parse(draft); if (!value || Array.isArray(value) || typeof value !== "object") throw new Error(t("connections.json_object")); void update(editing, true, value as Record<string, unknown>); } catch (e) { setError(messageOf(e)); } }}>{t("connections.save")}</button><button type="button" className="btn" onClick={() => setEditing(null)}>{t("common.cancel")}</button></div></section>}
      <div className="connection-list">
        {kind === "hook" && builtinHooks.map((hook) => <section key={hook.id} className="connection-row connection-builtin" data-kind="hook" data-builtin-hook={hook.id}>
          <div className="connection-info"><b>{t(hook.nameKey)}</b><span className="connection-state">{t("connections.always")}</span><p>{t(hook.descriptionKey)}</p></div>
          <div className="connection-actions"><Switch on disabled label={t("connections.locked", { name: t(hook.nameKey) })} onChange={() => {}} /></div>
        </section>)}
        {kind === "skill" && <section className="connection-row connection-builtin" data-kind="skill" data-builtin-skill="numbered-reply">
          <div className="connection-info"><b>numbered-reply</b><span className="connection-state">{t("connections.builtin")} {numberedReply ? t("common.enabled") : t("common.disabled")}</span><p>{t("connections.numbered")}</p></div>
          <div className="connection-actions"><Switch on={numberedReply} label={`numbered-reply: ${numberedReply ? t("common.disable") : t("common.enable")}`} disabled={busy} onChange={(on) => void toggleNumberedReply(on)} /></div>
        </section>}
        {entries.length === 0 && <p className="snote">{kind === "hook" ? t("connections.no_hooks") : kind === "skill" ? t("connections.no_skills") : t("connections.none")}{t("connections.import_hint")}</p>}{entries.map((entry) => <section key={entry.id} className="connection-row" data-kind={entry.kind} data-connection={entry.id}><div className="connection-info"><b>{entry.name}</b><span className="connection-state">{entry.changed ? t("connections.changed") : entry.imported ? entry.enabled ? t("connections.enabled") : t("connections.disabled") : entry.kind === "skill" ? t("connections.discovered") : t("connections.untrusted")}</span><div className="connection-source selectable">{entry.source}</div></div><div className="connection-actions">{!entry.imported && entry.kind !== "skill" && <button type="button" className="btn small" disabled={busy} onClick={() => void openPreview(entry.source)}>{t("connections.import")}</button>}<button type="button" className="btn small" disabled={busy} onClick={() => { if (entry.kind === "plugin") { void openPreview(entry.source); return; } setEditing(entry); setDraft(JSON.stringify(entry.config, null, 2)); setConfirmed(false); setPreview(null); }}>{t("common.edit")}</button>{entry.kind === "mcp" && <button type="button" className="btn small" disabled={busy || !entry.enabled || !entry.imported || entry.changed} onClick={() => void test(entry)}>{t("common.test_connection")}</button>}<Switch on={entry.enabled && !entry.changed} label={`${entry.enabled ? t("common.disable") : t("common.enable")} ${entry.name}`} disabled={busy} onChange={(enabled) => void update(entry, enabled)} /></div></section>)}
      </div>
      <p className="page-note">{t("connections.transport")}</p>
      </>}
    </div>
  );
}
