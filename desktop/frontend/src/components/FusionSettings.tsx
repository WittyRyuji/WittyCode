import { useEffect, useRef, useState } from "react";
import { X } from "lucide-react";
import { useStore } from "../store";
import { baseModelForChoice, findModel, planSpeedChoice, sourceLabel, unavailablePlanSpeed } from "../lib/models";
import { effortLabel, reasoningChoices } from "../lib/vocab";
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
  return <div className="fusion-step-budget fusion-timeout" role="group" aria-label="单个专家最长运行秒数" onKeyDown={(e) => { if (e.key === "Enter" && e.target instanceof HTMLInputElement && e.target.type === "number") { e.preventDefault(); save(); } }}>
    <SideRow label="最长秒数" limit={86400} adaptive={auto} value={draft} onAdaptive={setAuto} onValue={setDraft} />
    <button type="button" className="btn step-save" disabled={!dirty} onClick={save}>保存</button>
    {!auto && !valid && <div className="field-hint err" role="alert">手填值需要 1 到 86400 的整数。</div>}
  </div>;
}

export function fusionPreferenceText(value: number): string {
  const n = Math.max(0, Math.min(100, Math.round(value)));
  if (n === 0) return "0：成本优先";
  if (n === 100) return "100：质量优先";
  return `${n}；0 为成本优先，100 为质量优先`;
}

function PreferenceInput({ value, onChange }: { value: number; onChange: (value: number) => void }) {
  const [draft, setDraft] = useState(value);
  const sent = useRef(value);
  useEffect(() => { setDraft(value); sent.current = value; }, [value]);
  const commit = (next: number) => {
    if (next !== sent.current) { sent.current = next; onChange(next); }
  };
  return <div className="fusion-preference">
    <input type="range" min={0} max={100} step={1} value={draft} aria-label="成本与质量倾向"
      aria-valuetext={fusionPreferenceText(draft)}
      onChange={(e) => setDraft(Number(e.target.value))}
      onPointerUp={(e) => commit(Number(e.currentTarget.value))}
      onKeyUp={(e) => commit(Number(e.currentTarget.value))}
      onBlur={(e) => commit(Number(e.currentTarget.value))} />
    <div className="fusion-preference-labels"><span>0 · 成本优先</span><span>100 · 质量优先</span></div>
    <div className="fusion-preference-weights">当前 {draft}</div>
  </div>;
}

export function FusionSettings() {
  const s = useStore();
  const [catalog, setCatalog] = useState<ExpertCatalogView | null>(null);
  const name = (id: string) => findModel(s.models, id)?.label ?? unavailablePlanSpeed(s.models, id) ?? (id || "请选择");
  const available = fusionChoices(s.models, s.hiddenModels);
  const items = (selected: string[], choose: (id: string) => void, main = false, current = ""): MenuItem[] => available.map((model) => ({
    id: model.id,
    label: model.label,
    labelSuffix: model.labelSuffix,
    description: fusionDisabledReason(model, main) || (model.labelSuffix ? "可能消耗更多套餐额度" : sourceLabel(model.source, s.providers)),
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
    const base = role === "main" ? "主模型" : role === "worker" ? "工作模型" : "轻量模型";
    const label = role === "main" ? base : `${base} ${index + 1}`;
    const model = baseModelForChoice(s.models, id);
    const effort = fusionEffort(s.fusionReasoning, role, id);
    const choices = model ? reasoningChoices(model) : [];
    const unsupported = !!effort && !choices.some((item) => item.value === effort);
    const value = !id ? "思考等级" : effort ? `${effortLabel(effort)}${unsupported ? "（已不支持）" : ""}` : !model ? "模型不可用" : choices.length ? "默认" : "不支持";
    const removeLabel = `删除${label}：${name(id)}`;
    return <div className="fusion-model-row" key={`${role}:${index}:${id || "empty"}`} data-role={role} data-model={id} role="group" aria-label={`${label} ${name(id)}`}>
      <div className="fusion-model-picker" title={name(id)}>
        <Select value={model?.label ?? name(id)} valueSuffix={planSpeedChoice(model, id)?.label} items={modelItems} ariaLabel={`${label}选择：${name(id)}`} />
      </div>
      <div className="fusion-effort-picker" title={`${value}；思考等级按角色和模型独立保存，同一模型的其他角色不受影响。默认保留原有行为。`}>
        <Select value={value} disabled={!id || (!effort && !choices.length)} minWidth={160} ariaLabel={`${label}思考等级：${value}`} items={[
          { id: "default", label: "默认", checked: !effort, onSelect: () => setReasoning(role, id, "") },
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
    const label = role === "worker" ? "工作模型" : "轻量模型";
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
          value={`添加${label}`}
          ariaLabel={`添加${label}`}
          minWidth={180}
          disabled={!available.some((model) => !pool.includes(model.id) && !model.disabled)}
          items={available.filter((model) => !pool.includes(model.id)).map((model) => ({
            id: model.id,
            label: model.label,
            labelSuffix: model.labelSuffix,
            description: fusionDisabledReason(model) || (model.labelSuffix ? "可能消耗更多套餐额度" : sourceLabel(model.source, s.providers)),
            disabled: model.disabled,
            onSelect: () => set(key, [...pool, model.id]),
          }))}
        />
      </div>
    </div>;
  };

  return (
    <>
      <h3 className="settings-section-title">自有 Fusion</h3>
      <p className="page-note">在输入框的模型菜单选择 Fusion；已有会话也可在空闲时切换。修改配置后，Fusion 会话在下一轮发送时应用，不打断正在运行的主代理或专家。</p>
      <div className="fusion-seats">
        <Field label="主模型" hint="主代理负责任务分析、分配和最终验收。更换基础模型时，下轮发送前交接上下文；只换速度档不交接。">
          {modelRow(s.fusionMain, "main", items([s.fusionMain], (id) => set("fusionMain", id), true, s.fusionMain))}
        </Field>
        <Field label="工作模型" hint={t("fusion.affinity.hint")}>
          {poolRows("worker")}
        </Field>
        <Field label="轻量模型" hint="供简单任务使用，不会为了保活定时调用；顺序保留优先级，第一个仍写入旧版兼容字段。">
          {poolRows("light")}
        </Field>
      </div>
      <Field label="成本与质量倾向" hint="按已有的参考成本和质量给可用候选模型排序：0 是成本优先，100 是质量优先。不改变已绑定的工单，不承诺价格、结果质量、费用上限或账单金额。">
        <PreferenceInput value={s.fusionPreference} onChange={(v) => set("fusionPreference", v)} />
      </Field>
      <Field label="单个专家最长运行秒数" hint="Adaptive 为每轮执行估时。取消勾选后，每位专家每轮使用手填秒数，等待审批不计时。超时先收尾，主代理根据交接决定是否续派。">
        <TimeoutInput seconds={s.fusionMaxSeconds} adaptive={s.fusionMaxSecondsAdaptive}
          onSave={(seconds, adaptive) => set("fusionMaxSeconds", { seconds, adaptive })} />
      </Field>
      <Field label="委派步数范围" hint="勾选 Adaptive 的一侧由 Fusion 估算。手填最大步数只限制每位专家的一轮，续派时重新计算；全局单轮步数上限仍生效。普通对话不受这个范围限制。">
        <FusionStepBudget min={s.fusionStepsMin} minAdaptive={s.fusionStepsMinAdaptive} max={s.fusionStepsMax} maxAdaptive={s.fusionStepsMaxAdaptive}
          onSave={(lo, loAd, hi, hiAd) => set("fusionSteps", { min: lo, minAdaptive: loAd, max: hi, maxAdaptive: hiAd })} />
      </Field>
      <ExpertCatalog view={catalog} setView={setCatalog} />
      <p className="page-note">主代理决定委派次数；首次启用不设调用次数或 Token 上限，实际费用取决于模型和用量。已隐藏的模型不会出现在选择菜单；已选模型仍保留。</p>
      <p className="page-note">主代理和专家共用 WittyCode 权限、Plan 审批与证据保存。Devin 和 Factory 通过受控工具桥接入。Factory 还需要兼容的 CLI、机器托管策略和独立鉴权；无法确认时拒绝运行，不会改用其他模型。</p>
    </>
  );
}
