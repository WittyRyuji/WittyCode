import { t } from "../lib/locale";
import { useEffect, useState } from "react";
import { useStore } from "../store";
import { Field } from "./formkit";

/** Do not save each typed digit: an intermediate "2" while typing "200" could stop a running turn. */
export function StepLimitSetting() {
  const saved = useStore((s) => s.maxSteps);
  const setLimit = useStore((s) => s.setMaxSteps);
  const [draft, setDraft] = useState(String(saved));
  useEffect(() => setDraft(String(saved)), [saved]);
  const value = Number(draft);
  const valid = Number.isSafeInteger(value) && value >= 1;
  const save = () => { if (valid && value !== saved) setLimit(value); };
  return (
    <Field label={t("steps.limit")} hint={t("steps.hint")}>
      <div className="step-limit-setting">
        <input className="textin num" type="number" min={1} max={Number.MAX_SAFE_INTEGER} step={1} aria-label={t("steps.limit")} aria-invalid={!valid} value={draft}
          onChange={(e) => setDraft(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); save(); } }} />
        <button type="button" className="btn" disabled={!valid || value === saved} onClick={save}>{t("common.save")}</button>
      </div>
      {!valid && <div className="field-hint err" role="alert">{t("steps.positive")}</div>}
    </Field>
  );
}
