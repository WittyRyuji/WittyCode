import { t } from "../lib/locale";
import { useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, ArrowLeft, Check, ChevronRight, Copy, Loader2, Plus, Trash2, X } from "lucide-react";
import { useStore } from "../store";
import { bridge } from "../bridge-instance";
import { apiFormats, providerPresets, reasoningLevels } from "../lib/vocab";
import { envHintOf, envNamesOf, envVarText, sameProviderEndpoint } from "../lib/models";
import { LIVE } from "../mode";
import { API_EFFORTS, contextProblem, imagesAfterKindChange, imagesByDefault, modelSpecification, withRemoteFigures } from "../lib/providerDefaults";
import { messageOf } from "../lib/errors";
import type { DisplayMessage } from "../../types";
import { Message } from "./Message";
import { hasAdvancedProviderOptions, reasoningArgsProblem } from "../lib/reasoningArgs";
import { formatTokens } from "../lib/format";
import type { ApiKind, ApiModel, EnvState, KeyMode, ProviderDraft, RemoteModel } from "../../types";
import { Seg, Select, Stack, Switch, TextInput } from "./formkit";
import type { MenuItem } from "./ui";

/** The variable a provider at this address conventionally uses, so switching to "环境变量" starts from a sensible name. */
const suggestedVariable = (baseUrl: string) => {
  const p = providerPresets().find((x) => x.envName && x.baseUrl && x.baseUrl === baseUrl);
  return p?.envName ?? "";
};

/** What is known about the variable the user named, and what to do when it is not there. */
function EnvLine({ name, state, onRecheck }: { name: string; state: EnvState | null; onRecheck: () => void }) {
  const say = useStore((s) => s.say);
  if (state === null) return null;
  const command = t("provider.command", { name });
  return (
    <div className={`envline ${state}`}>
      <div className="envline-top">
        <span className="pdot" />
        {state === "set" && <span>{t("provider.readable")} <code>{name}</code></span>}
        {state === "pending" && <span>{t("provider.pending")}<b>{t("provider.restart")}</b> {t("provider.after_restart")}</span>}
        {state === "unset" && <span>{t("provider.not_found")} <code>{name}</code>{t("provider.set_command")}</span>}
        <button type="button" className="btn small" onClick={onRecheck}>
          {t("common.recheck")}
        </button>
      </div>
      {state === "unset" && (
        <div className="envline-cmd">
          <code className="selectable">{command}</code>
          <button
            type="button"
            className="icon-btn sm"
            title={t("common.copy")}
            aria-label={t("provider.copy_command")}
            onClick={() => {
              void navigator.clipboard?.writeText(command);
              say(t("provider.copied"));
            }}
          >
            <Copy size={13} />
          </button>
        </div>
      )}
    </div>
  );
}

let rowCounter = 0;
type KeyRow = { id: number; name: string; storedIndex?: number };
type EditableModel = ApiModel & { envKey?: string };
type EditorDraft = Omit<ProviderDraft, "models"> & { models: EditableModel[] };
const keyRow = (name = "", storedIndex?: number): KeyRow => ({ id: ++rowCounter, name, storedIndex });
const initialKeys = (existing?: ProviderDraft): KeyRow[] => existing?.keyMode === "protected" && existing.availableKeys?.length
  ? existing.availableKeys.map(({ name }, index) => keyRow(name, index))
  : [keyRow()];
const keyLabel = (name: string, index: number) => name.trim() || t("provider.numbered_key", { number: index + 1 });
const keyIndex = (model: ApiModel, count: number) => (model.selectedKeyIndex ?? 0) < count ? (model.selectedKeyIndex ?? 0) : 0;
const blankModel = (id: string, kind: ApiKind): ApiModel => ({ id, displayName: "", reasoning: "", images: imagesByDefault(kind) });

/** What the server's list says about a model fills the figures its row leaves empty; what the user typed stays. */
const withFigures = (m: ApiModel, found: Map<string, RemoteModel>): ApiModel => {
  const f = found.get(m.id.trim());
  return withRemoteFigures(m, f);
};

function draftFrom(editId: string, existing: ProviderDraft | undefined): EditorDraft {
  if (existing) {
    if (existing.keyMode !== "env") return existing;
    const names = envNamesOf(existing.keyHint);
    return { ...existing, keyHint: envVarText(existing.keyHint), models: existing.models.map((m) => ({
      ...m, envKey: names[m.selectedKeyIndex ?? 0],
    })) };
  }
  const presetId = editId.startsWith("new:") ? editId.slice(4) : "custom";
  const presets = providerPresets();
  const p = presets.find((x) => x.id === presetId) ?? presets[presets.length - 1]!;
  return {
    id: `p${Date.now().toString(36)}${++rowCounter}`,
    name: p.id === "custom" ? "" : p.name,
    kind: p.kind,
    baseUrl: p.baseUrl,
    keyMode: p.keyMode,
    keyHint: p.envName ?? "",
    bearer: p.bearer || undefined,
    models: p.models
      ? p.models.map((m) => ({ id: m.id, displayName: m.displayName ?? "", contextWindow: m.contextWindow, reasoning: "", images: m.images }))
      : [blankModel(p.example && p.id !== "lmstudio" && p.id !== "custom" ? p.example : "", p.kind)],
    headers: [],
    extraArgs: "",
    bedrock: p.kind === "bedrock-converse" ? { method: "aws-credentials", region: "us-west-2", profile: "" } : undefined,
  };
}

function validate(d: ProviderDraft): Record<string, string> {
  const e: Record<string, string> = {};
  if (!d.name.trim()) e.name = t("provider.missing_name");
  if (d.kind !== "bedrock-converse") {
    if (!d.baseUrl.trim()) e.baseUrl = t("common.required");
    else if (!/^https?:\/\/\S+$/.test(d.baseUrl.trim())) e.baseUrl = t("provider.invalid_url");
  }
  if (d.keyMode === "env" && !envNamesOf(envHintOf(d.keyHint)).length) e.key = t("provider.invalid_env");
  if (d.models.length === 0 || d.models.every((m) => !m.id.trim())) e.models = t("provider.missing_id");
  else if (new Set(d.models.map((m) => m.id.trim()).filter(Boolean)).size < d.models.filter((m) => m.id.trim()).length) e.models = t("provider.duplicate_id");
  if (!e.models) {
    const problem = d.models.filter((m) => m.id.trim()).map(contextProblem).find(Boolean);
    if (problem) e.models = problem;
  }
  if (d.extraArgs.trim()) {
    try {
      const v = JSON.parse(d.extraArgs);
      if (typeof v !== "object" || v === null || Array.isArray(v)) e.extraArgs = t("provider.json_object", { example: '{"temperature": 0.7}' });
    } catch {
      e.extraArgs = t("common.invalid_json");
    }
  }
  const reasoningProblem = d.kind === "bedrock-converse" ? "" : reasoningArgsProblem(d.reasoningArgs);
  if (reasoningProblem) e.reasoningArgs = reasoningProblem;
  return e;
}

export function ProviderEditor({ editId }: { editId: string }) {
  const existing = useStore((s) => s.providers.find((p) => p.id === editId));
  const { setProviderEdit, saveProvider, removeProvider, say } = useStore.getState();
  const [d, setD] = useState<EditorDraft>(() => draftFrom(editId, existing ? { ...existing, status: undefined } : undefined));
  const [envStates, setEnvStates] = useState<Record<string, EnvState>>({});
  const [recheck, setRecheck] = useState(0);
  const envNames = useMemo(() => d.keyMode === "env" ? envNamesOf(envHintOf(d.keyHint)) : [], [d.keyMode, d.keyHint]);
  useEffect(() => {
    setEnvStates({});
    if (!envNames.length) return;
    let live = true;
    bridge.providers
      .envStatus([...new Set(envNames)])
      .then((r) => live && setEnvStates(r))
      .catch((error) => say(messageOf(error)));
    return () => {
      live = false;
    };
  }, [envNames, recheck, say]);
  const [tried, setTried] = useState(false);
  const [test, setTest] = useState<{ busy: boolean; ok?: boolean; text?: DisplayMessage; figures?: { count: number; server: number; catalog: number; filled: number } }>({ busy: false });
  const [suggest, setSuggest] = useState<RemoteModel[] | null>(null);
  const [advanced, setAdvanced] = useState(hasAdvancedProviderOptions(existing));
  const [saving, setSaving] = useState(false);
  const [keyError, setKeyProblem] = useState("");
  const keyProblem = keyError && t(keyError);
  const [keyRows, setKeyRows] = useState(() => initialKeys(existing));
  const keyInputs = useRef(new Map<number, HTMLInputElement>());
  const connectionRevision = useRef(0);
  const isNew = !existing;
  const sameEndpoint = !!existing && sameProviderEndpoint(d, existing);
  const keepKey = sameEndpoint && existing?.keyMode === d.keyMode;
  const keyLabels = d.keyMode === "env" ? envNames : d.keyMode === "protected" ? keyRows.map((row, i) => keyLabel(row.name, i)) : [];
  const hasKeyChoice = keyLabels.length > 1;
  const selection = (model: EditableModel) => d.keyMode === "env" ? Math.max(0, envNames.indexOf(model.envKey ?? "")) : keyIndex(model, keyLabels.length);
  const errors = validate(d);
  const shown = (k: string) => (tried ? errors[k] : undefined);
  const resetConnection = (clearKey = false) => {
    if (clearKey) keyInputs.current.forEach((input) => { input.value = ""; });
    connectionRevision.current++;
    setKeyProblem("");
    setTest({ busy: false });
    setSuggest(null);
  };
  const requestDraft = (): ProviderDraft | null => {
    if (d.keyMode === "env" && !envNames.length) {
      setTried(true);
      return null;
    }
    const draft = { ...d, keyHint: d.keyMode === "env" ? envHintOf(d.keyHint) : d.keyHint,
      models: d.models.map((model) => {
        const { envKey: _, ...m } = model;
        return { ...m, selectedKeyIndex: selection(model) || undefined };
      }) };
    if (d.keyMode === "protected") {
      const newApiKeys = keyRows.map(({ id, name, storedIndex }) => {
        const value = keyInputs.current.get(id)?.value.trim();
        return { name: name.trim(), key: value ? (LIVE ? value : "demo-key") : undefined, storedIndex: keepKey ? storedIndex : undefined };
      });
      if (newApiKeys.some(({ key, storedIndex }) => !key && storedIndex === undefined)) {
        setKeyProblem(existing?.keyMode === "protected" && !sameEndpoint
          ? "provider.reenter"
          : "provider.missing_key");
        return null;
      }
      return { ...draft, newApiKeys };
    } else if (d.keyMode === "inline" && !keepKey) {
      setKeyProblem("provider.new_source");
      return null;
    }
    return draft;
  };
  const set = <K extends keyof ProviderDraft>(k: K, v: ProviderDraft[K]) => {
    if (["baseUrl", "keyHint", "bearer", "headers"].includes(k)) resetConnection(k === "baseUrl");
    setD((x) => ({ ...x, [k]: v }));
  };
  const setModel = (i: number, patch: Partial<EditableModel>) => setD((x) => ({ ...x, models: x.models.map((m, j) => (j === i ? { ...m, ...patch } : m)) }));
  const removeKey = (index: number) => {
    resetConnection();
    setKeyRows((rows) => rows.filter((_, i) => i !== index));
    setD((x) => ({ ...x, models: x.models.map((m) => {
      const selected = keyIndex(m, keyRows.length);
      return { ...m, selectedKeyIndex: selected === index ? 0 : selected > index ? selected - 1 : selected };
    }) }));
  };

  const keyModes: { id: KeyMode; label: string }[] = [
    { id: "env", label: t("provider.environment") },
    { id: "none", label: t("provider.keyless") },
    { id: "protected", label: t("provider.direct") },
  ];
  const bedrockMethods = [
    { value: "aws-credentials", label: t("provider.aws"), hint: t("provider.aws_hint") },
    { value: "credentials-command", label: t("provider.export"), hint: t("provider.export_hint") },
    { value: "environment-api-key", label: "Bedrock API Key", hint: t("provider.bedrock_hint") },
  ] as const;
  /** Configurable API levels; the provider remains responsible for accepting the selected level. */
  const rowEfforts = reasoningLevels().filter((r) => API_EFFORTS.some((value) => value === r.value));
  const presets = providerPresets();
  const formats = apiFormats();
  const presetItems: MenuItem[] = presets.map((p) => ({
    id: p.id,
    label: p.name,
    description: p.local ? t("provider.local") : p.baseUrl.replace(/^https?:\/\//, "") || undefined,
    onSelect: () => {
      resetConnection(true);
      setKeyRows(initialKeys());
      setD(draftFrom(`new:${p.id}`, undefined));
    },
  }));
  const kindItems: MenuItem[] = (Object.keys(formats) as ApiKind[]).map((k) => ({
    id: k,
    label: formats[k].label,
    description: formats[k].hint,
    checked: d.kind === k,
    onSelect: () => {
      if (k === d.kind) return;
      resetConnection(true);
      setD((x) => ({
        ...x,
        kind: k,
        models: x.models.map((m) => ({ ...m, images: imagesAfterKindChange(m.images, x.kind, k), selectedKeyIndex: k === "bedrock-converse" ? undefined : m.selectedKeyIndex })),
        bearer: k === "anthropic" ? x.bearer : undefined,
        reasoningArgs: k === "bedrock-converse" ? undefined : x.reasoningArgs,
        reasoningArgsMixed: k === "bedrock-converse" ? undefined : x.reasoningArgsMixed,
        bedrock: k === "bedrock-converse" ? (x.bedrock ?? { method: "aws-credentials", region: "us-west-2", profile: "" }) : undefined,
        keyMode: k === "bedrock-converse" ? "none" : x.kind === "bedrock-converse" ? "env" : x.keyMode,
        keyHint: x.kind === "bedrock-converse" ? suggestedVariable(x.baseUrl) : x.keyHint,
      }));
    },
  }));

  const runTest = async () => {
    const draft = requestDraft();
    if (!draft) return;
    const revision = ++connectionRevision.current;
    setTest({ busy: true });
    try {
      const r = await bridge.providers.test(draft);
      if (revision === connectionRevision.current) setTest({ busy: false, ok: r.ok, text: r.error ?? r.text });
    } catch (error) {
      if (revision !== connectionRevision.current) return;
      setTest({ busy: false });
      say(messageOf(error));
    }
  };
  const fetchModels = async () => {
    const draft = requestDraft();
    if (!draft) return;
    const revision = ++connectionRevision.current;
    setSuggest(null);
    setTest({ busy: true });
    try {
      const found = await bridge.providers.listModels(draft);
      if (revision !== connectionRevision.current) return;
      const byId = new Map(found.map((m) => [m.id, m]));
      const filled = d.models.filter((m) => {
        const next = withFigures(m, byId);
        return next.contextWindow !== m.contextWindow || next.maxOutput !== m.maxOutput;
      }).length;
      if (filled) setD((x) => ({ ...x, models: x.models.map((m) => withFigures(m, byId)) }));
      const serverWindows = found.filter((m) => m.contextWindow && m.contextSource !== "catalog").length;
      const catalogWindows = found.filter((m) => m.contextSource === "catalog").length;
      setTest({ busy: false, ok: found.length > 0, figures: { count: found.length, server: serverWindows, catalog: catalogWindows, filled } });
      setSuggest(found);
    } catch (error) {
      if (revision !== connectionRevision.current) return;
      setTest({ busy: false });
      say(messageOf(error));
    }
  };
  const save = async () => {
    setTried(true);
    const draft = requestDraft();
    if (!draft || Object.keys(errors).length) return;
    setSaving(true);
    const ok = await saveProvider({ ...draft, name: d.name.trim(), baseUrl: d.baseUrl.trim(), models: draft.models.filter((m) => m.id.trim()).map((m) => ({ ...m, id: m.id.trim() })) });
    setSaving(false);
    if (ok) {
      keyInputs.current.forEach((input) => { input.value = ""; });
      setProviderEdit(null);
    }
  };

  const testMessage = !test.figures ? test.text : !test.figures.count ? t("provider.no_list")
    : t("provider.list_result", test.figures) + t("provider.enter_windows") +
      (test.figures.filled ? t("provider.filled", { count: test.figures.filled }) : "");
  const isBedrock = d.kind === "bedrock-converse";
  const kindInfo = formats[d.kind];

  return (
    <div className="pe">
      <button type="button" className="back" onClick={() => setProviderEdit(null)}>
        <ArrowLeft size={14} /> {t("settings.accounts")}
      </button>
      <h3 className="pe-title">{isNew ? t("provider.add_api") : t("provider.edit_named", { name: existing!.name })}</h3>

      <section className="pe-sec">
        <h4>{t("provider.basics")}</h4>
        {isNew && (
          <Stack label={t("provider.start")} hint={t("provider.start_hint")}>
            <Select value={presets.find((p) => p.name === d.name)?.name ?? t("provider.pick")} items={presetItems} minWidth={300} />
          </Stack>
        )}
        <Stack label={t("common.name")} error={shown("name")} hint={t("provider.name_hint")}>
          <TextInput label={t("common.name")} value={d.name} onChange={(v) => set("name", v)} placeholder={t("provider.name_example")} invalid={!!shown("name")} />
        </Stack>
        <Stack label={t("provider.kind")} hint={kindInfo.hint}>
          <Select value={kindInfo.label} items={kindItems} minWidth={380} />
        </Stack>
        {!isBedrock && (
          <Stack label="Base URL" error={shown("baseUrl")} hint={t("provider.base_hint")}>
            <TextInput label="Base URL" mono value={d.baseUrl} onChange={(v) => set("baseUrl", v)} placeholder="https://api.example.com/v1" invalid={!!shown("baseUrl")} />
          </Stack>
        )}
      </section>

      <section className="pe-sec">
        <h4>{isBedrock ? t("provider.aws") : t("provider.key")}</h4>
        {isBedrock ? (
          <>
            <Stack label={t("provider.credentials")} hint={bedrockMethods.find((m) => m.value === d.bedrock?.method)?.hint}>
              <Select
                value={bedrockMethods.find((m) => m.value === d.bedrock?.method)?.label ?? ""}
                items={bedrockMethods.map((m) => ({ id: m.value, label: m.label, description: m.hint, checked: d.bedrock?.method === m.value, onSelect: () => set("bedrock", { ...d.bedrock!, method: m.value }) }))}
                minWidth={340}
              />
            </Stack>
            <div className="pe-row">
              <Stack label={t("provider.region")}>
                <TextInput label={t("provider.aws_region")} mono value={d.bedrock?.region ?? ""} onChange={(v) => set("bedrock", { ...d.bedrock!, region: v })} placeholder="us-west-2" width={180} />
              </Stack>
              <Stack label={t("provider.profile")}>
                <TextInput label={t("provider.aws_profile")} mono value={d.bedrock?.profile ?? ""} onChange={(v) => set("bedrock", { ...d.bedrock!, profile: v })} placeholder="my-aws-profile" width={220} />
              </Stack>
            </div>
          </>
        ) : (
          <>
            {d.keyMode === "inline" && (
              <div className="pe-warn" role="note">
                <AlertTriangle size={15} />
                <div>
                  {t("provider.legacy")}<b>{t("provider.plain")}</b>{t("provider.legacy_file")}<code>{d.keyHint}</code>{t("provider.legacy_hint")}{keyProblem && <div className="stack-err">{keyProblem}</div>}
                </div>
              </div>
            )}
            <Seg
              value={d.keyMode}
              options={keyModes}
              onChange={(m) => {
                if (m === d.keyMode) return;
                resetConnection(true);
                const hint = m === "env"
                  ? (existing?.keyMode === "env" && sameEndpoint ? envVarText(existing.keyHint) : suggestedVariable(d.baseUrl))
                  : "";
                if (m === "protected") setKeyRows(initialKeys(existing));
                const savedModels = sameEndpoint && existing?.keyMode === m ? draftFrom(editId, existing).models : [];
                setD((x) => ({ ...x, keyMode: m, keyHint: hint, models: x.models.map((model) => {
                  const saved = savedModels.find((row) => row.id === model.id);
                  return { ...model, selectedKeyIndex: saved?.selectedKeyIndex, envKey: saved?.envKey };
                }) }));
              }}
            />
            {d.keyMode === "protected" && (
              <>
                <div className="pe-warn" role="note">
                  <AlertTriangle size={15} />
                  <div><b>{t("provider.discourage")}</b>{t("provider.direct_hint")}{!LIVE && t("provider.demo_warning")}</div>
                </div>
                <Stack label="API Key" error={keyProblem} hint={keepKey
                  ? t("provider.keep_hint")
                  : t("provider.key_name_hint")}>
                  {keyRows.map((row, i) => (
                    <div key={row.id} className="hrow">
                      <TextInput label={t("provider.key_name", { number: i + 1 })} value={row.name} placeholder={t("provider.key_optional", { number: i + 1 })} onChange={(name) => setKeyRows((rows) => rows.map((x) => x.id === row.id ? { ...x, name } : x))} />
                      <TextInput label={i === 0 ? "API Key" : `API Key ${i + 1}`} type="password" mono
                        placeholder={keepKey && row.storedIndex !== undefined ? t("provider.keep") : t("provider.enter")}
                        inputRef={(input) => { if (input) keyInputs.current.set(row.id, input); else keyInputs.current.delete(row.id); }}
                        onChange={() => resetConnection()} />
                      <button type="button" className="icon-btn sm" aria-label={t("provider.delete_key_number", { number: i + 1 })} title={t("provider.delete_key")} disabled={keyRows.length === 1} onClick={() => removeKey(i)}>
                        <Trash2 size={14} />
                      </button>
                    </div>
                  ))}
                  <div className="pe-btns">
                    <button type="button" className="btn small" onClick={() => { resetConnection(); setKeyRows((rows) => [...rows, keyRow()]); }}>
                      <Plus size={13} /> {t("provider.add_key")}
                    </button>
                  </div>
                </Stack>
              </>
            )}
            {d.keyMode === "env" && (
              <>
                <Stack label={t("provider.environment")} error={shown("key")} hint={t("provider.env_hint", { syntax: "${}" })}>
                  <TextInput label={t("provider.environment")} mono value={d.keyHint}
                    onChange={(v) => set("keyHint", v.replace(/(^|,)(\s*)\$\{([A-Za-z_][A-Za-z0-9_]*)\}(?=\s*(?:,|$))/g, "$1$2$3"))}
                    placeholder="OPENROUTER_API_KEY, OPENROUTER_API_KEY_2" invalid={!!shown("key")} />
                </Stack>
                {[...new Set(envNames)].map((name) => <EnvLine key={name} name={name} state={Object.hasOwn(envStates, name) ? envStates[name]! : null} onRecheck={() => setRecheck((n) => n + 1)} />)}
              </>
            )}
            {d.keyMode === "none" && <p className="pe-note">{t("provider.keyless_hint")}</p>}
            {d.kind === "anthropic" && d.keyMode !== "none" && (
              <div className="pe-check">
                <Switch on={!!d.bearer} onChange={(v) => set("bearer", v)} label={t("provider.bearer")} />
                <span>
                  {t("provider.with")} <code>Authorization: Bearer</code> {t("provider.send")} <span className="muted-text">{t("provider.bearer_hint")}</span>
                </span>
              </div>
            )}
          </>
        )}
      </section>

      <section className="pe-sec">
        <h4>{t("provider.models_title")}</h4>
        {shown("models") && <div className="stack-err">{shown("models")}</div>}
        {hasKeyChoice && <p className="pe-note">{t("provider.multi_key")}</p>}
        <div className={`mtable${hasKeyChoice ? " with-keys" : ""}`} role="table">
          <div className="mrow mhead" role="row">
            <span>{t("provider.model_id")}</span>
            <span>{t("provider.display_name")}</span>
            <span>{t("provider.window")}</span>
            <span>{t("provider.output")}</span>
            <span>{t("common.reasoning")}</span>
            {hasKeyChoice && <span>API Key</span>}
            <span>{t("provider.images")}</span>
            <span />
          </div>
          {d.models.map((m, i) => (
            <div key={i} className="mrow" role="row">
              <TextInput label={t("provider.model_id")} mono value={m.id} onChange={(v) => setModel(i, { id: v })} placeholder={t("provider.wire_name")} />
              <TextInput label={t("provider.display_name")} value={m.displayName} onChange={(v) => setModel(i, { displayName: v })} placeholder={m.id || t("provider.menu_name")} />
              <span title={m.contextWindow ? t("provider.override") : modelSpecification(m.id) ? t("provider.spec", { size: modelSpecification(m.id)!.contextWindow, source: modelSpecification(m.id)!.source }) : t("provider.unknown")}>
                <TextInput label={t("provider.window")} type="number" mono width="100%" value={String(m.contextWindow ?? "")} onChange={(v) => setModel(i, { contextWindow: v ? Number(v) : undefined })} placeholder={modelSpecification(m.id) ? String(modelSpecification(m.id)!.contextWindow) : t("provider.unknown_required")} invalid={tried && !!m.id.trim() && !!contextProblem(m)} />
              </span>
              <TextInput label={t("provider.output")} type="number" mono value={String(m.maxOutput ?? "")} onChange={(v) => setModel(i, { maxOutput: v ? Number(v) : undefined })} placeholder={t("provider.api_default")} />
              <Select
                value={m.reasoning ? (rowEfforts.find((r) => r.value === m.reasoning)?.label ?? m.reasoning) : t("effort.none")}
                minWidth={160}
                items={[
                  { id: "none", label: t("effort.none"), description: t("provider.no_efforts"), checked: !m.reasoning, onSelect: () => setModel(i, { reasoning: "" }) },
                  ...rowEfforts.map((r) => ({ id: r.value, label: r.label, description: t("provider.default_effort", { level: r.label }), checked: m.reasoning === r.value, onSelect: () => setModel(i, { reasoning: r.value }) })),
                ]}
              />
              {hasKeyChoice && <Select
                ariaLabel={t("provider.model_key", { model: m.id || i + 1 })}
                value={keyLabels[selection(m)] ?? ""}
                minWidth={160}
                items={keyLabels.map((label, index) => ({
                  id: String(index), label, checked: index === selection(m),
                  onSelect: () => setModel(i, d.keyMode === "env" ? { envKey: label } : { selectedKeyIndex: index }),
                }))}
              />}
              <Switch on={m.images} onChange={(v) => setModel(i, { images: v })} label={t("provider.has_images")} />
              <button type="button" className="icon-btn sm" aria-label={t("provider.delete_model")} title={t("provider.delete_model")} onClick={() => set("models", d.models.filter((_, j) => j !== i))}>
                <Trash2 size={14} />
              </button>
            </div>
          ))}
        </div>
        <div className="pe-btns">
          <button type="button" className="btn small" onClick={() => set("models", [...d.models, blankModel("", d.kind)])}>
            <Plus size={13} /> {t("provider.add_model")}
          </button>
          {!isBedrock && (
            <button type="button" className="btn small" disabled={test.busy} onClick={fetchModels}>
              {t("provider.discover")}
            </button>
          )}
        </div>
        {suggest && suggest.length > 0 && (
          <div className="suggest-ids">
            <span className="muted-text">{t("provider.click_add")}</span>
            {suggest.map((s) => {
              const have = d.models.some((m) => m.id === s.id);
              return (
                <button
                  key={s.id}
                  type="button"
                  className={`id-chip${have ? " have" : ""}`}
                  disabled={have}
                  title={s.contextWindow ? t("provider.figures", { window: formatTokens(s.contextWindow), output: s.maxOutput ? t("provider.max_figure", { size: formatTokens(s.maxOutput) }) : "" }) : undefined}
                  onClick={() => set("models", [...d.models.filter((m) => m.id.trim()), withRemoteFigures(blankModel(s.id, d.kind), s)])}
                >
                  {have && <Check size={11} />} {s.id}
                  {s.contextWindow ? <span className="muted-text"> · {formatTokens(s.contextWindow)}</span> : null}
                </button>
              );
            })}
          </div>
        )}
        <p className="pe-note">{t("provider.options_hint")}</p>
        <p className="pe-note">{t("provider.window_hint")}</p>
      </section>

      <section className="pe-sec">
        <button type="button" className="disclose" aria-expanded={advanced} onClick={() => setAdvanced((v) => !v)}>
          <ChevronRight size={14} className={advanced ? "down" : ""} /> {t("common.advanced")}
        </button>
        {advanced && (
          <div className="pe-adv">
            <Stack label={t("provider.headers")} hint={t("provider.headers_hint")}>
              {d.headers.map((h, i) => (
                <div key={i} className="hrow">
                  <TextInput label={t("provider.header_name")} mono value={h.k} onChange={(v) => set("headers", d.headers.map((x, j) => (j === i ? { ...x, k: v } : x)))} placeholder="X-Custom-Header" />
                  <TextInput label={t("provider.header_value")} mono value={h.v} onChange={(v) => set("headers", d.headers.map((x, j) => (j === i ? { ...x, v } : x)))} placeholder={t("provider.value")} />
                  <button type="button" className="icon-btn sm" aria-label={t("provider.delete_header")} onClick={() => set("headers", d.headers.filter((_, j) => j !== i))}>
                    <X size={14} />
                  </button>
                </div>
              ))}
              <div className="pe-btns">
                <button type="button" className="btn small" onClick={() => set("headers", [...d.headers, { k: "", v: "" }])}>
                  <Plus size={13} /> {t("provider.add_header")}
                </button>
              </div>
            </Stack>
            <Stack label={t("provider.extra_json")} error={shown("extraArgs")} hint={t("provider.extra_hint")}>
              <textarea className="textin selectable mono area" rows={3} spellCheck={false} aria-label={t("provider.extra")} value={d.extraArgs} onChange={(e) => set("extraArgs", e.target.value)} placeholder='{"temperature": 0.7, "top_p": 0.9}' />
            </Stack>
            {!isBedrock && <Stack label={t("provider.effort_json")} error={shown("reasoningArgs")} hint={d.reasoningArgsMixed
              ? t("provider.mixed_hint", { empty: "{}" })
              : t("provider.effort_hint")}>
              <textarea className="textin selectable mono area" rows={4} spellCheck={false} aria-label={t("provider.effort_args")} value={d.reasoningArgs ?? ""} onChange={(e) => set("reasoningArgs", e.target.value)} placeholder='{"off": {"thinking": {"type": "disabled"}}}' />
            </Stack>}
          </div>
        )}
      </section>

      <p className="pe-note">{t("provider.destination")} <code>models.json</code>{t("provider.format")}<code>customModels</code>{t("provider.billing")}</p>

      <footer className="pe-foot">
        <button type="button" className="btn" disabled={test.busy} onClick={runTest}>
          {test.busy ? <Loader2 size={14} className="spin" /> : null} {t("common.test_connection")}
        </button>
        {testMessage && !test.busy && <span className={`test-res ${test.ok ? "ok" : "bad"}`}>{test.ok ? <Check size={14} /> : <X size={14} />} <Message value={testMessage} /></span>}
        <span className="spacer" />
        {!isNew && (
          <button type="button" className="btn danger" onClick={() => removeProvider(editId)}>
            {t("common.delete")}
          </button>
        )}
        <button type="button" className="btn" onClick={() => setProviderEdit(null)}>
          {t("common.cancel")}
        </button>
        <button type="button" className="btn primary" disabled={saving} onClick={save}>
          {t("common.save")}
        </button>
      </footer>
    </div>
  );
}
