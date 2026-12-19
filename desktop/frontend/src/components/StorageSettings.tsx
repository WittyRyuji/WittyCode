import { t } from "../lib/locale";
import { useEffect, useMemo, useState } from "react";
import { LIVE } from "../mode";
import { liveCall } from "../liveBridge";
import { messageOf } from "../lib/errors";
import type { DisplayMessage } from "../../types";
import { Message } from "./Message";
import type { StorageCategoryView, StorageView } from "../../protocol";
import { Field, Seg, Switch, TextInput } from "./formkit";

const GIB = 1024 ** 3;
const SHARE_SCALE = 1_000_000;
const COLORS: Record<string, string> = { history: "#9db8d9", dump: "#d9b78a", cache: "#9cc4a5", index: "#b3a4d9" };

export function formatBytes(n: number): string {
  if (n >= GIB) return `${(n / GIB).toFixed(1)} GiB`;
  if (n >= 1024 ** 2) return `${(n / 1024 ** 2).toFixed(1)} MiB`;
  if (n >= 1024) return `${(n / 1024).toFixed(1)} KiB`;
  return `${n} B`;
}

/** One share input as a percent, or null when it is not a usable 0–100 number. */
export function shareValue(raw: string): number | null {
  if (raw.trim() === "") return null;
  const n = Number(raw);
  return Number.isFinite(n) && n >= 0 && n <= 100 ? n : null;
}

/** The split may be saved only when it totals exactly 100 — same rule as the backend's Decimal check. */
export function sharesComplete(values: Array<number | null>): boolean {
  let total = 0;
  for (const v of values) if (v === null) return false; else total += Math.round(v * SHARE_SCALE);
  return total === 100 * SHARE_SCALE;
}

/** The running total for the hint line, in hundredths of a percent. */
export function sharesTotal(values: Array<number | null>): number {
  let total = 0;
  for (const v of values) total += v === null ? 0 : Math.round(v * 100);
  return total / 100;
}

const DEMO: StorageView = {
  maxBytes: 8 * GIB,
  alertAt: 80,
  fullPolicy: "stop",
  shares: { history: 60, dump: 15, cache: 15, index: 10 },
  autoclean: ["cache", "index"],
  categories: [
    { id: "history", labelKey: "storage.history", share: 60, budget: 4.8 * GIB, used: null, known: false, over: false },
    { id: "dump", labelKey: "storage.dump", share: 15, budget: 1.2 * GIB, used: null, known: false, over: false },
    { id: "cache", labelKey: "storage.cache", share: 15, budget: 1.2 * GIB, used: 40 * 1024 ** 2, known: true, over: false },
    { id: "index", labelKey: "storage.index", share: 10, budget: 0.8 * GIB, used: 6 * 1024 ** 2, known: true, over: false },
  ],
  total: { used: null, known: false, alerted: false },
};

/** The occupancy donut: real measured bytes only; a category the application does not measure is
 *  listed as "未统计" and never drawn as zero. */
function UsageChart({ view }: { view: StorageView }) {
  const known = view.categories.filter((c) => c.known && (c.used ?? 0) > 0);
  const measured = known.reduce((sum, c) => sum + (c.used ?? 0), 0);
  const R = 54;
  const C = 2 * Math.PI * R;
  let offset = 0;
  return (
    <div className="storage-usage">
      <svg viewBox="0 0 140 140" className="storage-donut" role="img" aria-label={t("storage.usage")}>
        <circle cx="70" cy="70" r={R} fill="none" strokeWidth="18" className="storage-donut-track" />
        {known.map((c) => {
          const part = measured ? (c.used ?? 0) / measured : 0;
          const dash = `${part * C} ${C}`;
          const el = <circle key={c.id} cx="70" cy="70" r={R} fill="none" stroke={COLORS[c.id] ?? "#bbb"} strokeWidth="18" strokeDasharray={dash} strokeDashoffset={-offset * C} transform="rotate(-90 70 70)" />;
          offset += part;
          return el;
        })}
        <text x="70" y="66" textAnchor="middle" className="storage-donut-num">{measured ? formatBytes(measured) : "—"}</text>
        <text x="70" y="82" textAnchor="middle" className="storage-donut-cap">{t("storage.known")}</text>
      </svg>
      <div className="storage-legend">
        {view.categories.map((c: StorageCategoryView) => (
          <div key={c.id} className="storage-row">
            <span className="storage-swatch" style={{ background: c.known ? COLORS[c.id] ?? "#bbb" : "#cfcfcf" }} />
            <span className="storage-name">{t(c.labelKey)}</span>
            <span className="storage-used">{c.known ? formatBytes(c.used ?? 0) : t("storage.unknown")}</span>
            <span className="storage-budget">{t("storage.quota")} {formatBytes(c.budget)}{c.over ? t("storage.over") : ""}</span>
          </div>
        ))}
        <div className="storage-row storage-total">
          <span className="storage-name">{t("storage.total")}</span>
          <span className="storage-used">
            {view.total.known ? formatBytes(view.total.used ?? 0) : t("storage.partial", { size: formatBytes(measured) })}
          </span>
          <span className="storage-budget">{t("storage.limit")} {formatBytes(view.maxBytes)}{view.total.alerted ? t("storage.alert") : ""}</span>
        </div>
      </div>
    </div>
  );
}

export function StorageSettings() {
  const [view, setView] = useState<StorageView | null>(LIVE ? null : DEMO);
  const [error, setError] = useState<DisplayMessage | { key: string }>("");
  const [busy, setBusy] = useState(false);
  const [gib, setGib] = useState("");
  const [alert, setAlert] = useState("");
  const [shares, setShares] = useState<Record<string, string>>({});

  useEffect(() => {
    if (!LIVE) return;
    liveCall("storage.get", {}).then(setView).catch((e) => setError(messageOf(e)));
  }, []);
  useEffect(() => {
    if (!view) return;
    setGib((view.maxBytes / GIB).toFixed(view.maxBytes % GIB ? 2 : 0));
    setAlert(String(view.alertAt));
    setShares(Object.fromEntries(view.categories.map((c) => [c.id, String(c.share)])));
  }, [view]);

  const send = async (key: "maxBytes" | "shares" | "alertAt" | "fullPolicy" | "autoclean", value: number | string | string[] | Record<string, number>) => {
    setBusy(true); setError("");
    try { if (LIVE) setView(await liveCall("storage.set", { key, value })); }
    catch (e) { setError(messageOf(e)); }
    finally { setBusy(false); }
  };

  const shareValues = useMemo(() => view?.categories.map((c) => shareValue(shares[c.id] ?? "")) ?? [], [shares, view]);
  const parsedShares = useMemo(() => {
    if (shareValues.some((v) => v === null)) return null;
    return Object.fromEntries((view?.categories ?? []).map((c, i) => [c.id, shareValues[i]])) as Record<string, number>;
  }, [shareValues, view]);
  const sharesOk = sharesComplete(shareValues);
  const sharesChanged = parsedShares !== null && (view?.categories ?? []).some((c) => parsedShares[c.id] !== c.share);

  if (!view) return <div className="field-hint">{t("file.reading")}</div>;
  const commitGib = () => {
    const n = Number(gib);
    if (Number.isFinite(n) && n * GIB === view.maxBytes) return;
    if (!Number.isFinite(n) || n <= 0) { setError({ key: "storage.invalid_limit" }); return; }
    void send("maxBytes", Math.round(n * GIB));
  };
  const commitAlert = () => {
    const n = Number(alert);
    if (Number.isInteger(n) && n === view.alertAt) return;
    if (!Number.isInteger(n) || n < 10 || n > 100) { setError({ key: "storage.invalid_threshold" }); return; }
    void send("alertAt", n);
  };

  return (
    <>
      <Field label={t("storage.max")} hint={t("storage.max_hint")}>
        <span className="storage-inline" onBlur={commitGib}>
          <TextInput label={t("storage.gib")} type="number" value={gib} width={90} onChange={setGib} onEnter={commitGib} />
          <span className="field-hint">GiB</span>
        </span>
      </Field>
      <Field label={t("storage.shares")} hint={t("storage.shares_hint")}>
        <div className="storage-shares">
          {view.categories.map((c) => (
            <label key={c.id} className="storage-share">
              <span>{t(c.labelKey)}</span>
              <TextInput label={t("storage.share", { name: t(c.labelKey) })} type="number" value={shares[c.id] ?? ""} width={70} onChange={(v) => setShares((s) => ({ ...s, [c.id]: v }))} />
              <span className="field-hint">% → {formatBytes(Math.floor(view.maxBytes * (parsedShares?.[c.id] ?? 0) / 100))}</span>
            </label>
          ))}
          <div className="storage-share-sum">
            {t("storage.total")} <b className={sharesOk ? "" : "storage-bad"}>{sharesTotal(shareValues).toFixed(2)}%</b>
            <button type="button" className="btn" disabled={busy || !sharesOk || !sharesChanged} onClick={() => void send("shares", parsedShares ?? {})}>
              {t("storage.save")}
            </button>
          </div>
        </div>
      </Field>
      <Field label={t("storage.threshold")} hint={t("storage.threshold_hint")}>
        <span className="storage-inline" onBlur={commitAlert}>
          <TextInput label={t("storage.percent")} type="number" value={alert} width={70} onChange={setAlert} onEnter={commitAlert} />
          <span className="field-hint">%</span>
        </span>
      </Field>
      <Field label={t("storage.full")} hint={t("storage.full_hint")}>
        <Seg<"stop" | "autoclean">
          value={view.fullPolicy}
          onChange={(v) => void send("fullPolicy", v)}
          options={[{ id: "stop", label: t("storage.manual") }, { id: "autoclean", label: t("storage.auto") }]}
        />
      </Field>
      {view.fullPolicy === "autoclean" && (
        <Field label={t("storage.consent")} hint={t("storage.consent_hint")}>
          <div className="storage-autoclean">
            {view.categories.map((c) => {
              const implemented = c.id === "dump";
              return (
                <label key={c.id} className="storage-autoclean-row">
                  <Switch
                    on={view.autoclean.includes(c.id)}
                    label={t("storage.clean", { name: t(c.labelKey), status: implemented ? "" : t("storage.unavailable") })}
                    disabled={!implemented}
                    onChange={(v) => void send("autoclean", v ? [...view.autoclean, c.id] : view.autoclean.filter((x) => x !== c.id))}
                  />
                  <span>{t(c.labelKey)}{!implemented ? t("storage.no_clean") : ""}{!c.known ? t("storage.no_meter") : ""}</span>
                </label>
              );
            })}
          </div>
        </Field>
      )}
      {error && <div className="stack-err"><Message value={typeof error === "object" && "key" in error ? t(error.key) : error} /></div>}
      <Field label={t("storage.usage")} hint={t("storage.summary")}>
        <UsageChart view={view} />
      </Field>
    </>
  );
}
