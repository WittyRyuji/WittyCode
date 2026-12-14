import { t } from "../lib/locale";
import { useEffect, useState } from "react";
import { DEFAULT_RECONNECT_INTERVAL, DEFAULT_RECONNECT_LIMIT } from "../../page/reducer";
import { useStore } from "../store";
import { Field } from "./formkit";

function RetryNumber({ label, hint, saved, min, max, onSave }: {
  label: string; hint: string; saved: number; min: number; max: number; onSave: (n: number) => void;
}) {
  const [draft, setDraft] = useState(String(saved));
  useEffect(() => setDraft(String(saved)), [saved]);
  const value = Number(draft);
  const valid = draft !== "" && Number.isSafeInteger(value) && value >= min && value <= max;
  return (
    <Field label={label} hint={hint}>
      <form className="step-limit-setting" onSubmit={(e) => { e.preventDefault(); if (valid && value !== saved) onSave(value); }}>
        <input className="textin num" type="number" min={min} max={max} step={1} aria-label={label} aria-invalid={!valid}
          value={draft} onChange={(e) => setDraft(e.target.value)} />
        <button className="btn" type="submit" disabled={!valid || value === saved}>{t("common.save")}</button>
      </form>
      {!valid && <div className="field-hint err" role="alert">{t("reconnect.range", { min, max })}</div>}
    </Field>
  );
}

export function ReconnectSettings() {
  const interval = useStore((s) => s.reconnectInterval);
  const limit = useStore((s) => s.reconnectLimit);
  const setInterval = useStore((s) => s.setReconnectInterval);
  const setLimit = useStore((s) => s.setReconnectLimit);
  return (
    <section className="reconnect-settings">
      <h3 className="settings-section-title">{t("reconnect.settings")}</h3>
      <p className="page-note">{t("reconnect.hint")}</p>
      <RetryNumber label={t("reconnect.interval")} hint={t("reconnect.interval_hint", { seconds: DEFAULT_RECONNECT_INTERVAL })}
        saved={interval} min={1} max={3600} onSave={setInterval} />
      <RetryNumber label={t("reconnect.limit")} hint={t("reconnect.limit_hint", { count: DEFAULT_RECONNECT_LIMIT })}
        saved={limit} min={0} max={DEFAULT_RECONNECT_LIMIT} onSave={setLimit} />
    </section>
  );
}
