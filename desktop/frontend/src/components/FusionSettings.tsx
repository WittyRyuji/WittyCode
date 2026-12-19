import { useEffect, useRef, useState } from "react";
import { X } from "lucide-react";
import { useStore } from "../store";
import { baseModelForChoice, findModel, planSpeedChoice, sourceLabel, unavailablePlanSpeed } from "../lib/models";
import { effortLabel, fusionPreferenceText, reasoningChoices } from "../lib/vocab";
import { fusionEffort, withFusionEffort, type FusionRole } from "../lib/fusionReasoning";
import { t } from "../lib/locale";
import type { ExpertCatalogView, FusionSettingKey, SettingValue } from "../../protocol";
import { Field, Select, Switch } from "./formkit";
import { fusionChoices, fusionDisabledReason } from "./fusionModels";
import { FusionStepBudget, SideRow } from "./FusionStepBudget";
import type { MenuItem } from "./ui";
import { ExpertCatalog } from "./ExpertCatalog";

function TimeoutInput({ seconds, adaptive, onSave }: { seconds: number; adaptive: boolean; onSave: (n: number, on: boolean) => void }) {
  const [draft, setDraft] = useState(String(seconds));
  const [auto, setAuto] = useState(adaptive);
  useEffect(() => { setDraft(String(seconds)); setAuto(adaptive); }, [seconds, adaptive]);
  const n = Number(draft);
  const valid = Number.isSafeInteger(n) && n >= 1 && n <= 86400;
  const remembered = valid ? n : seconds;
  const dirty = (auto || valid) && (auto !== adaptive || remembered !== seconds);
  const save = () => { if (dirty) onSave(remembered, auto); };
  return <div className="fusion-step-budget fusion-timeout" role="group" aria-label={t("fusion.timeout")} onKeyDown={(e) => { if (e.key === "Enter" && e.target instanceof HTMLInputElement && e.target.type === "number") { e.preventDefault(); save(); } }}>
    <SideRow label={t("fusion.seconds")} limit={86400} adaptive={auto} value={draft} onAdaptive={setAuto} onValue={setDraft} />
    <button type="button" className="btn step-save" disabled={!dirty} onClick={save}>{t("common.save")}</button>
    {!auto && !valid && <div className="field-hint err" role="alert">{t("fusion.seconds_range")}</div>}
  </div>;
}

function PreferenceInput({ value, onChange }: { value: number; onChange: (value: number) => void }) {
  const [draft, setDraft] = useState(value);
  const sent = useRef(value);
  useEffect(() => { setDraft(value); sent.current = value; }, [value]);
  const commit = (next: number) => {
    if (next !== sent.current) { sent.current = next; onChange(next); }
  };
  return <div className="fusion-preference">
    <input type="range" min={0} max={100} step={1} value={draft} aria-label={t("fusion.preference")}
      aria-valuetext={fusionPreferenceText(draft)}
      onChange={(e) => setDraft(Number(e.target.value))}
      onPointerUp={(e) => commit(Number(e.currentTarget.value))}
      onKeyUp={(e) => commit(Number(e.currentTarget.value))}
      onBlur={(e) => commit(Number(e.currentTarget.value))} />
    <div className="fusion-preference-labels"><span>{t("fusion.cost_label")}</span><span>{t("fusion.quality_label")}</span></div>
    <div className="fusion-preference-weights">{t("fusion.current")} {draft}</div>
  </div>;
}

export function FusionSettings() {
  const s = useStore();
  const [catalog, setCatalog] = useState<ExpertCatalogView | null>(null);
  const name = (id: string) => findModel(s.models, id)?.label ?? unavailablePlanSpeed(s.models, id) ?? (id || t("fusion.select"));
  const available = fusionChoices(s.models, s.hiddenModels);
  const items = (selected: string[], choose: (id: string) => void, main = false, current = ""): MenuItem[] => available.map((model) => ({
    id: model.id,
    label: model.label,
    labelSuffix: model.labelSuffix,
    description: fusionDisabledReason(model, main) || (model.labelSuffix ? t("menu.usage") : sourceLabel(model.source, s.providers)),
    checked: selected.includes(model.id),
    disabled: model.disabled || (model.id !== current && selected.includes(model.id)),
    onSelect: () => choose(model.id),
  }));
  const set = (key: FusionSettingKey, value: SettingValue) => s.setFusionSetting(key, value);
  const setReasoning = (role: FusionRole, id: string, effort: string) => set("fusionReasoning", withFusionEffort(s.fusionReasoning, role, id, effort));

  const affinityRow = (id: string, label: string) => {
    const saved = s.fusionAffinities[id];
    const selected = catalog?.experts.find((e) => e.stableId === saved?.identity && e.enabled);
    const save = (identity: string, exclusive: boolean) => {
      const next = { ...s.fusionAffinities };
      if (identity) next[id] = { identity, exclusive };
      else delete next[id];
      set("fusionAffinities", next);
    };
    const none = t("fusion.affinity.none");
    const exclusive = t("fusion.affinity.exclusive");
    return <div className="fusion-affinity">
      <span>{t("fusion.affinity.label")}</span>
      <Select value={selected?.name ?? none} disabled={!catalog} ariaLabel={`${label} ${t("fusion.affinity.label")}`} items={[
        { id: "", label: none, checked: !selected, onSelect: () => save("", false) },
        ...(catalog?.experts ?? []).map((entry) => ({
          id: entry.stableId, label: entry.name, description: entry.name === entry.stableId ? undefined : entry.stableId,
          checked: selected?.stableId === entry.stableId, disabled: !entry.enabled,
          onSelect: () => save(entry.stableId, !!selected && saved.exclusive),
        })),
      ]} />
      <span>{exclusive}</span>
      <Switch label={`${label} ${exclusive}`} disabled={!selected} on={!!selected && saved.exclusive}
        onChange={(on) => selected && save(selected.stableId, on)} />
      {catalog && saved && !selected && <div className="field-hint err" role="status">
        {t("fusion.affinity.unavailable", { identity: saved.identity })}
      </div>}
    </div>;
  };

  const modelRow = (id: string, role: FusionRole, modelItems: MenuItem[], index = 0, remove?: () => void) => {
    const base = role === "main" ? t("fusion.main") : role === "worker" ? t("fusion.worker") : t("fusion.light");
    const label = role === "main" ? base : `${base} ${index + 1}`;
    const model = baseModelForChoice(s.models, id);
    const effort = fusionEffort(s.fusionReasoning, role, id);
    const choices = model ? reasoningChoices(model) : [];
    const unsupported = !!effort && !choices.some((item) => item.value === effort);
    const value = !id ? t("fusion.effort") : effort ? `${effortLabel(effort)}${unsupported ? t("fusion.no_longer") : ""}` : !model ? t("fusion.unavailable") : choices.length ? t("common.default") : t("fusion.unsupported");
    const removeLabel = t("fusion.remove", { role: label, model: name(id) });
    return <div className="fusion-model-row" key={`${role}:${index}:${id || "empty"}`} data-role={role} data-model={id} role="group" aria-label={`${label} ${name(id)}`}>
      <div className="fusion-model-picker" title={name(id)}>
        <Select value={model?.label ?? name(id)} valueSuffix={planSpeedChoice(model, id)?.label} items={modelItems} ariaLabel={t("fusion.pick", { role: label, model: name(id) })} />
      </div>
      <div className="fusion-effort-picker" title={t("fusion.level_hint", { value })}>
        <Select value={value} disabled={!id || (!effort && !choices.length)} minWidth={160} ariaLabel={t("fusion.level", { role: label, level: value })} items={[
          { id: "default", label: t("common.default"), checked: !effort, onSelect: () => setReasoning(role, id, "") },
          ...choices.map((choice) => ({ id: choice.value, label: choice.label, checked: effort === choice.value, onSelect: () => setReasoning(role, id, choice.value) })),
        ]} />
      </div>
      {remove && <button type="button" className="btn danger fusion-model-remove" title={removeLabel} aria-label={removeLabel} onClick={remove}>
        <X size={16} aria-hidden="true" />
      </button>}
      {role === "worker" && id && affinityRow(id, label)}
    </div>;
  };

  const replacePool = (role: "worker" | "light", pool: string[], index: number, id: string) => {
    if (id && pool.includes(id)) return;
    const next = [...pool];
    if (!id) next.splice(index, 1);
    else if (index < next.length) next[index] = id;
    else next.push(id);
    set(role === "worker" ? "fusionWorkers" : "fusionLights", next);
  };

  const poolRows = (role: "worker" | "light") => {
    const pool = role === "worker" ? s.fusionWorkers : s.fusionLights;
    const rows = pool.length ? pool : [""];
    const key = role === "worker" ? "fusionWorkers" : "fusionLights";
    const label = role === "worker" ? t("fusion.worker") : t("fusion.light");
    return <div className="fusion-model-list" data-pool={role}>
      {rows.map((id, index) => modelRow(
        id,
        role,
        items(pool, (next) => replacePool(role, pool, index, next), false, id),
        index,
        id ? () => replacePool(role, pool, index, "") : undefined,
      ))}
      <div className="fusion-model-add">
        <Select
          value={t("fusion.add", { role: label })}
          ariaLabel={t("fusion.add", { role: label })}
          minWidth={180}
          disabled={!available.some((model) => !pool.includes(model.id) && !model.disabled)}
          items={available.filter((model) => !pool.includes(model.id)).map((model) => ({
            id: model.id,
            label: model.label,
            labelSuffix: model.labelSuffix,
            description: fusionDisabledReason(model) || (model.labelSuffix ? t("menu.usage") : sourceLabel(model.source, s.providers)),
            disabled: model.disabled,
            onSelect: () => set(key, [...pool, model.id]),
          }))}
        />
      </div>
    </div>;
  };

  return (
    <>
      <h3 className="settings-section-title">{t("fusion.title")}</h3>
      <p className="page-note">{t("fusion.hint")}</p>
      <div className="fusion-seats">
        <Field label={t("fusion.main")} hint={t("fusion.main_hint")}>
          {modelRow(s.fusionMain, "main", items([s.fusionMain], (id) => set("fusionMain", id), true, s.fusionMain))}
        </Field>
        <Field label={t("fusion.worker")} hint={t("fusion.affinity.hint")}>
          {poolRows("worker")}
        </Field>
        <Field label={t("fusion.light")} hint={t("fusion.light_hint")}>
          {poolRows("light")}
        </Field>
      </div>
      <Field label={t("fusion.preference")} hint={t("fusion.balance_hint")}>
        <PreferenceInput value={s.fusionPreference} onChange={(v) => set("fusionPreference", v)} />
      </Field>
      <Field label={t("fusion.timeout")} hint={t("fusion.time_hint")}>
        <TimeoutInput seconds={s.fusionMaxSeconds} adaptive={s.fusionMaxSecondsAdaptive}
          onSave={(seconds, adaptive) => set("fusionMaxSeconds", { seconds, adaptive })} />
      </Field>
      <Field label={t("fusion.band")} hint={t("fusion.band_hint")}>
        <FusionStepBudget min={s.fusionStepsMin} minAdaptive={s.fusionStepsMinAdaptive} max={s.fusionStepsMax} maxAdaptive={s.fusionStepsMaxAdaptive}
          onSave={(lo, loAd, hi, hiAd) => set("fusionSteps", { min: lo, minAdaptive: loAd, max: hi, maxAdaptive: hiAd })} />
      </Field>
      <ExpertCatalog view={catalog} setView={setCatalog} />
      <p className="page-note">{t("fusion.cost_hint")}</p>
      <p className="page-note">{t("fusion.permission_hint")}</p>
    </>
  );
}
