import { useEffect, useState } from "react";
import { LIVE } from "../mode";
import { liveCall } from "../liveBridge";
import { messageOf } from "../lib/errors";
import type { DisplayMessage } from "../../types";
import { Message } from "./Message";
import { t } from "../lib/locale";
import { defaultExpertTools, EXPERT_TOOLS, toolsFromMarkdown, withExpertTools } from "../lib/expertTools";
import { useStore } from "../store";
import type { ExpertCatalogView, ExpertDetail, ExpertDraft, ExpertSummary } from "../../protocol";
import { Select, Stack, Switch } from "./formkit";

const DESIGN_WORK_TYPES = ["execute", "manage", "review", "research", "verify", "observe"]
  .map((id) => ({ id, labelKey: `fusion.expert.${id}` }));

function designExpert(stableId: string, name: string, workType: string, tags: string[], enabled = true): ExpertSummary {
  return {
    stableId, name, workType, tags, enabled, version: 0,
    mdPath: `design/${stableId}.md`, contentHash: stableId, bodyTokens: 180,
    role: workType, created: 1, updated: 1, builtin: true,
  };
}

let designCatalog = {
  revision: 0,
  entries: [
    designExpert("Coder", "Coder", "execute", []),
    designExpert("Runner", "Runner", "verify", []),
    designExpert("QualitySampler", "QualitySampler", "review", []),
    designExpert("Observer", "Observer", "observe", []),
    designExpert("Researcher", "Researcher", "research", []),
  ],
  markdown: {
    Coder: "---\ndescription: 实现和修复\n---\n按目标完成实现，并保持改动可验证。",
    Runner: "---\ndescription: 运行验证\n---\n运行命令、收集证据并回报事实。",
    QualitySampler: "---\ndescription: 独立审查\n---\n核对实现是否满足验收条件。",
    Observer: "---\ndescription: 观察专家运行\n---\n报告循环、越界或停滞。",
    Researcher: `---\ndescription: ${t("fusion.expert.research")}\n---\n${t("fusion.expert.researcher")}`,
  } as Record<string, string>,
};

const clone = <T,>(value: T): T => JSON.parse(JSON.stringify(value)) as T;
const viewOf = () => ({ revision: designCatalog.revision, experts: clone(designCatalog.entries), workTypes: DESIGN_WORK_TYPES });
const splitTags = (text: string) => [...new Set(text.split(/\s+/).map((tag) => tag.trim()).filter(Boolean))];

async function designCall(method: string, params: Record<string, unknown>): Promise<unknown> {
  if (method === "experts.list") return viewOf();
  if (method === "experts.get") {
    const expert = designCatalog.entries.find((entry) => entry.stableId === params.stableId);
    if (!expert) throw new Error(t("expert.missing"));
    const markdown = designCatalog.markdown[expert.stableId];
    const [, header, ...body] = markdown.split(/^---$/m);
    return { expert: clone(expert), markdown, description: header?.match(/^description: *(.*)$/m)?.[1] ?? "", body: body.join("---").trim(), tools: toolsFromMarkdown(markdown, defaultExpertTools(expert.workType)) };
  }
  const id = String(params.stableId ?? "").trim();
  if (method === "experts.setEnabled") {
    const expert = designCatalog.entries.find((entry) => entry.stableId === id);
    if (!expert || expert.builtin) throw new Error(expert?.builtin ? t("expert.builtin_required") : t("expert.missing"));
    expert.enabled = params.enabled === true;
    expert.version += 1;
    designCatalog.revision += 1;
    return viewOf();
  }
  if (method === "experts.delete") {
    const expert = designCatalog.entries.find((entry) => entry.stableId === id);
    if (!expert || expert.builtin) throw new Error(expert?.builtin ? t("expert.builtin_required") : t("expert.missing"));
    designCatalog.entries = designCatalog.entries.filter((entry) => entry.stableId !== id);
    delete designCatalog.markdown[id];
    designCatalog.revision += 1;
    return viewOf();
  }
  if (method === "experts.create" || method === "experts.update") {
    const name = String(params.name ?? "").trim();
    const workType = String(params.workType ?? "");
    const markdown = String(params.markdown ?? designCatalog.markdown[id] ?? "");
    if (!id || !name || !markdown.trim()) throw new Error(t("expert.invalid"));
    const tags = splitTags(String(params.tags ?? ""));
    if (method === "experts.create") {
      if (designCatalog.entries.some((entry) => entry.stableId === id)) throw new Error(t("expert.duplicate"));
      const expert: ExpertSummary = { ...designExpert(id, name, workType, tags, params.enabled !== false), builtin: false, version: 1, created: Date.now() / 1000, updated: Date.now() / 1000 };
      designCatalog.entries.push(expert);
      designCatalog.markdown[id] = markdown;
    } else {
      const expert = designCatalog.entries.find((entry) => entry.stableId === id);
      if (!expert) throw new Error(t("expert.missing"));
      if (params.expectedVersion !== expert.version) throw new Error(t("expert.changed"));
      if (!expert.builtin) Object.assign(expert, { workType, tags, enabled: params.enabled !== false });
      Object.assign(expert, { name, updated: Date.now() / 1000 });
      expert.version += 1;
      designCatalog.markdown[id] = markdown;
    }
    designCatalog.revision += 1;
    return viewOf();
  }
  throw new Error(t("expert.unknown"));
}

async function expertCall(method: "experts.list", params?: Record<string, never>): Promise<ExpertCatalogView>;
async function expertCall(method: "experts.get", params: { stableId: string }): Promise<ExpertDetail>;
async function expertCall(method: "experts.create" | "experts.update" | "experts.setEnabled" | "experts.delete", params: Record<string, unknown>): Promise<ExpertCatalogView>;
async function expertCall(method: string, params: Record<string, unknown> = {}): Promise<unknown> {
  if (!LIVE) return designCall(method, params);
  switch (method) {
    case "experts.list": return liveCall("experts.list");
    case "experts.get": return liveCall("experts.get", params as { stableId: string });
    case "experts.create": return liveCall("experts.create", params as unknown as Required<ExpertDraft>);
    case "experts.update": return liveCall("experts.update", params as Partial<ExpertDraft> & { stableId: string; expectedVersion?: number });
    case "experts.setEnabled": return liveCall("experts.setEnabled", params as { stableId: string; enabled: boolean });
    default: return liveCall("experts.delete", params as { stableId: string });
  }
}

/** Versioned expert catalog editor. It edits application data directly (not session state), so it intentionally talks to
 *  the application API instead of adding another copy to the live-data reducer. */
export function ExpertCatalog({ view, setView }: { view: ExpertCatalogView | null; setView: (next: ExpertCatalogView) => void }) {
  const s = useStore();
  const [detail, setDetail] = useState<ExpertDetail | null>(null);
  const [creating, setCreating] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<DisplayMessage>("");
  const [result, setResult] = useState<{ key: string; version?: number } | null>(null);
  const [templateActive, setTemplateActive] = useState(false);
  const [draft, setDraft] = useState({ stableId: "", name: "", workType: "execute", tags: "", enabled: true, markdown: "" });
  const [description, setDescription] = useState("");
  const [body, setBody] = useState("");

  const load = async (selectId?: string) => {
    setBusy(true); setError("");
    try {
      const next = await expertCall("experts.list");
      setView(next);
      const id = selectId ?? detail?.expert.stableId ?? next.experts[0]?.stableId;
      if (id) await open(id, true);
    } catch (e) { setError(messageOf(e)); }
    finally { setBusy(false); }
  };

  const open = async (stableId: string, silent = false) => {
    if (!silent) { setBusy(true); setError(""); setResult(null); }
    try {
      const next = await expertCall("experts.get", { stableId });
      setDetail(next); setCreating(false);
      setDescription(next.description); setBody(next.body);
      setDraft({
        stableId: next.expert.stableId,
        name: next.expert.name,
        workType: next.expert.workType,
        tags: next.expert.tags.join(" "),
        enabled: next.expert.enabled,
        markdown: next.markdown,
      });
    } catch (e) { setError(messageOf(e)); }
    finally { if (!silent) setBusy(false); }
  };

  useEffect(() => { void load(); }, []);

  const workItems = (view?.workTypes ?? DESIGN_WORK_TYPES).map((type) => ({ id: type.id, label: `${t(type.labelKey)} · ${type.id}`, checked: draft.workType === type.id, onSelect: () => setDraft((cur) => ({ ...cur, workType: type.id, ...(creating ? { markdown: withExpertTools(cur.markdown, defaultExpertTools(type.id)) } : {}) })) }));
  const markdown = creating && templateActive ? draft.markdown + t("expert.template") : draft.markdown;
  const tools = toolsFromMarkdown(draft.markdown, detail?.tools ?? defaultExpertTools(draft.workType));
  const toolItems = EXPERT_TOOLS.map((tool) => ({
    id: tool.id, label: t(tool.labelKey),
    checked: tools.includes(tool.id),
    onSelect: () => setDraft((cur) => {
      const current = toolsFromMarkdown(cur.markdown, detail?.tools ?? defaultExpertTools(cur.workType));
      const selected = tool.id === "all" ? (current.includes("all") ? [] : ["all"])
        : current.includes(tool.id) ? current.filter((id) => id !== tool.id)
        : [...current.filter((id) => id !== "all"), tool.id];
      return { ...cur, markdown: withExpertTools(cur.markdown, selected) };
    }),
  }));
  const selected = detail?.expert;
  const builtin = Boolean(selected?.builtin) && !creating;
  const textChanged = builtin && (description !== detail?.description || body !== detail?.body);
  const tags = splitTags(draft.tags);
  const dirty = Boolean(detail) && (
    textChanged || draft.name !== detail!.expert.name || draft.workType !== detail!.expert.workType ||
    tags.join(" ") !== detail!.expert.tags.join(" ") || draft.enabled !== detail!.expert.enabled || draft.markdown !== detail!.markdown
  );

  const choose = (stableId: string) => {
    if (!dirty || creating) return void open(stableId);
    s.openDialog({ title: t("expert.discard"), body: t("expert.form"), confirmLabel: t("rules.switch"), danger: true, onConfirm: () => void open(stableId) });
  };
  const startCreate = () => {
    setTemplateActive(true);
    setCreating(true); setDetail(null); setError(""); setResult(null);
    setDraft({ stableId: "", name: "", workType: "execute", tags: "", enabled: true, markdown: withExpertTools("---\ndescription: \n---\n", defaultExpertTools("execute")) });
  };
  const save = async () => {
    setBusy(true); setError(""); setResult(null);
    try {
      const method = creating ? "experts.create" : "experts.update";
      const edits = builtin ? { stableId: draft.stableId, name: draft.name,
        ...(textChanged || draft.markdown !== detail?.markdown ? { markdown: withExpertTools(`---\ndescription: ${description}\n---\n${body}`, tools) } : {}) } : { ...draft, markdown };
      const next = await expertCall(method, { ...edits, ...(!creating && { expectedVersion: selected?.version }) });
      setView(next); setCreating(false);
      await open(draft.stableId, true);
      const saved = next.experts.find((entry) => entry.stableId === draft.stableId);
      if (saved) setResult(creating ? { key: "expert.created" } : { key: "expert.saved", version: saved.version });
    } catch (e) { setError(messageOf(e)); }
    finally { setBusy(false); }
  };
  const setEnabled = async (enabled: boolean) => {
    if (!selected) return;
    setBusy(true); setError(""); setResult(null);
    try {
      setView(await expertCall("experts.setEnabled", { stableId: selected.stableId, enabled }));
      await open(selected.stableId, true);
      setResult({ key: enabled ? "expert.enabled" : "expert.disabled" });
    } catch (e) { setError(messageOf(e)); }
    finally { setBusy(false); }
  };
  const remove = () => {
    if (!selected) return;
    s.openDialog({
      title: t("dialog.delete_provider", { name: selected.name }),
      body: t("expert.deleted_hint"),
      confirmLabel: t("common.delete"), danger: true,
      onConfirm: () => void (async () => {
        setBusy(true); setError(""); setResult(null);
        try {
          const next = await expertCall("experts.delete", { stableId: selected.stableId });
          setView(next); setDetail(null); setCreating(false);
          if (next.experts[0]) await open(next.experts[0].stableId, true);
          setResult({ key: "expert.deleted" });
        } catch (e) { setError(messageOf(e)); }
        finally { setBusy(false); }
      })(),
    });
  };

  return <section className="expert-catalog providers" aria-label={t("expert.catalog")}>
    <h3 className="settings-section-title">{t("expert.title")}</h3>
    <p className="page-note">{t("expert.hint")}</p>
    <div className="pcard">
      <div className="pcard-head">
        <div>
          <h4>{t("expert.directory")}</h4>
          <div className="pstate">{(view?.experts.length ?? 0)} {t("expert.revision")} {view?.revision ?? "—"}</div>
        </div>
        <div className="pcard-actions">
          <button type="button" className="btn small" disabled={busy} onClick={() => void load()}>{t("expert.refresh")}</button>
          <button type="button" className="btn small primary" disabled={busy} onClick={startCreate}>{t("expert.new")}</button>
        </div>
      </div>
      <div className="pcard-row expert-picker-row">
        <Select
          value={creating ? t("expert.new") : selected ? selected.name : t("expert.select")}
          ariaLabel={t("expert.dropdown")}
          disabled={busy || !view?.experts.length}
          items={(view?.experts ?? []).map((expert) => ({
            id: expert.stableId,
            label: `${expert.enabled ? "" : t("expert.off")}${expert.name}`,
            description: `${expert.workType} · v${expert.version}${expert.builtin ? t("expert.builtin") : ""}${expert.tags.length ? ` · ${expert.tags.join(" ")}` : ""}`,
            checked: selected?.stableId === expert.stableId,
            onSelect: () => choose(expert.stableId),
          }))}
        />
      </div>
    </div>

    {(detail || creating) && <div className="pcard expert-editor">
      <div className="pcard-head">
        <div>
          <h4>{creating ? t("expert.new") : draft.name || selected?.name}</h4>
          <div className="pstate">{creating ? t("expert.versioned") : `v${selected?.version} · ${selected?.enabled ? t("expert.on_state") : t("expert.off_state")}${builtin ? (selected?.version === 0 ? t("expert.original") : t("expert.internal")) : ""}`}</div>
        </div>
        {!creating && !builtin && <div className="pcard-actions">
          <button type="button" className="btn small" disabled={busy} onClick={() => void setEnabled(!selected?.enabled)}>{selected?.enabled ? t("common.disable") : t("common.enable")}</button>
          <button type="button" className="btn small danger" disabled={busy} onClick={remove}>{t("common.delete")}</button>
        </div>}
      </div>
      <div className="pe-row">
        <div style={{ flex: "1 1 240px" }}><Stack label={t("expert.id")} hint={t("expert.id_hint")}><input className="textin mono selectable" value={draft.stableId} aria-label={t("expert.id_label")} placeholder={t("expert.id_example")} disabled={busy || !creating} onChange={(e) => setDraft({ ...draft, stableId: e.target.value.trim() })} /></Stack></div>
        <div style={{ flex: "1 1 240px" }}><Stack label={t("provider.display_name")}><input className="textin selectable" value={draft.name} aria-label={t("expert.name")} disabled={busy} onChange={(e) => setDraft({ ...draft, name: e.target.value })} /></Stack></div>
      </div>
      <Stack label={t("expert.tools")} hint={t("expert.tools_hint")}>
        <Select value={toolItems.filter((item) => item.checked).map((item) => item.label).join(t("common.list_separator")) || t("expert.no_tools")} ariaLabel={t("expert.tools_label")} disabled={busy} items={toolItems} />
      </Stack>
      {builtin ? <>
        <Stack label={t("expert.description")} hint={selected?.stableId === "Researcher" && selected.version === 0 ? t("fusion.expert.researcher") : undefined}><input className="textin selectable" aria-label={t("expert.description_label")} value={description} disabled={busy} onChange={(e) => setDescription(e.target.value)} /></Stack>
        <Stack label={t("expert.role")} hint={t("expert.role_hint")}>
          <textarea className="rules-editor selectable" rows={6} aria-label={t("expert.role_label")} value={body} disabled={busy} spellCheck={false} onChange={(e) => setBody(e.target.value)} />
        </Stack>
      </> : <>
      <div className="pe-row">
        <div style={{ flex: "1 1 240px" }}><Stack label={t("expert.work")} hint={t("expert.work_hint")}><Select value={workItems.find((item) => item.checked)?.label ?? draft.workType} ariaLabel={t("expert.work_label")} disabled={busy} items={workItems} /></Stack></div>
        <div style={{ flex: "0 0 auto" }}><Stack label={t("common.enable")}><div className="pe-check"><Switch on={draft.enabled} disabled={busy} label={t("expert.enabled_label")} onChange={(enabled) => setDraft({ ...draft, enabled })} /><span>{draft.enabled ? t("expert.on_state") : t("expert.off_state")}</span></div></Stack></div>
      </div>
      <Stack label={t("memory.tags")} hint={t("expert.tags_hint")}>
        <input className="textin selectable" value={draft.tags} aria-label={t("expert.tags")} placeholder={t("expert.example_tags")} disabled={busy} onChange={(e) => setDraft({ ...draft, tags: e.target.value })} />
        <div className="expert-tag-chips">{tags.map((tag) => <span key={tag} className="src-tag">{tag}</span>)}</div>
      </Stack>
      <Stack label={t("expert.markdown")} hint={t("expert.markdown_hint")}>
        <textarea className="rules-editor selectable" rows={13} value={markdown} aria-label={t("expert.markdown_label")} disabled={busy} spellCheck={false} onChange={(e) => { setTemplateActive(false); setDraft({ ...draft, markdown: e.target.value }); }} />
      </Stack>
      </>}
      {selected && !builtin && <div className="pcard-meta selectable">{selected.mdPath} · {selected.contentHash.slice(0, 23)} {t("expert.approx")} {selected.bodyTokens} tokens</div>}
      <div className="pe-btns">
        <button type="button" className="btn primary" disabled={busy || (!creating && !dirty) || !draft.stableId.trim() || !draft.name.trim() || !(builtin ? body : draft.markdown).trim()} onClick={() => void save()}>{creating ? t("expert.create") : t("expert.save")}</button>
        {creating && <button type="button" className="btn" disabled={busy} onClick={() => { setCreating(false); if (view?.experts[0]) void open(view.experts[0].stableId); }}>{t("common.cancel")}</button>}
        {!creating && dirty && <span className="field-hint">{t("expert.dirty")}</span>}
      </div>
    </div>}
    {error && <p role="alert" className="connection-error"><Message value={error} /></p>}
    {result && <p role="status" className="connection-result">{t(result.key, result.version === undefined ? {} : { version: result.version })}</p>}
  </section>;
}
