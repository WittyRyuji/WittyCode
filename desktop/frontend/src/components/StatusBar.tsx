import { t } from "../lib/locale";
import { useId } from "react";
import { currentSession, useStore } from "../store";
import { Message } from "./Message";
import type { ContextState, Speed, Usage } from "../../types";
import { cacheHitRate, formatCount, formatSpeed, formatTokens, usageTotal } from "../lib/format";
import { StateDot, Tip } from "./ui";
import { usageGradient, usagePercent, usageSlices } from "../lib/usage";
import type { ModelChoice } from "../../types";

const UNKNOWN = "—";

function ContextTip({ c }: { c: ContextState }) {
  return (
    <div className="tip-lines">
      <b>{t("status.context")}</b>
      <div>{t("status.context_hint")}</div>
      <div>
        {t("status.used")}{c.used === null ? (c.compacted ? t("status.compacted") : t("status.pending")) : c.used.toLocaleString()}
      </div>
      <div>
        {t("status.window")}{c.window <= 0 ? t("status.unknown_window") : c.model
          ? t("status.model_window", { count: c.window.toLocaleString(), model: c.model })
          : t("status.context_window", { count: c.window.toLocaleString() })}
      </div>
    </div>
  );
}

/** `Context 10K/999K ▮▮▮▯▯▯`: how much of the model's window the conversation fills. Nothing else is drawn on the bar.
 *  A window that is not known yet (0) reads `Context 12K/—` over an empty bar. */
function ContextMeter({ c }: { c: ContextState }) {
  const known = c.window > 0;
  const fill = c.used === null || !known ? 0 : Math.min(1, c.used / c.window);
  return (
    <Tip text={<ContextTip c={c} />} className="ctxmeter">
      <span className="k">Context</span>
      <span className="v">
        {c.used === null ? UNKNOWN : formatTokens(c.used)}/{known ? formatTokens(c.window) : UNKNOWN}
      </span>
      <span className="meter" aria-hidden>
        {known && <span className="meter-fill" style={{ width: `${fill * 100}%` }} />}
      </span>
    </Tip>
  );
}

function ModelUsageChart({ total, byModel, models }: { total: number; byModel?: Record<string, number>; models: ModelChoice[] }) {
  const prefix = useId();
  const slices = usageSlices(total, byModel, models);
  if (!slices.length) return null;
  let angle = -Math.PI / 2;
  const wedges = slices.map((slice) => {
    const start = angle;
    angle += slice.share * Math.PI * 2;
    return `M60,60 L${60 + 60 * Math.cos(start)},${60 + 60 * Math.sin(start)} A60,60 0 ${slice.share > 0.5 ? 1 : 0},1 ${60 + 60 * Math.cos(angle)},${60 + 60 * Math.sin(angle)} Z`;
  });
  return (
    <div className="usage-models">
      <svg className="usage-pie" viewBox="0 0 120 120" role="img" aria-label={t("status.shares", { shares: slices.map((s) => `${s.label} ${usagePercent(s.share)}`).join("，") })}>
        <defs>{slices.map((s, i) => {
          const [start, end] = usageGradient(s.color);
          return <linearGradient key={s.id} id={`${prefix}-${i}`} x1="0" y1="0" x2="1" y2="1"><stop stopColor={start} /><stop offset="1" stopColor={end} /></linearGradient>;
        })}</defs>
        {slices.map((s, i) => slices.length === 1
          ? <circle key={s.id} cx="60" cy="60" r="60" fill={`url(#${prefix}-${i})`} />
          : <path key={s.id} d={wedges[i]} fill={`url(#${prefix}-${i})`} />)}
      </svg>
      <ul className="usage-legend">
        {slices.map((s) => (
          <li key={s.id} data-model={s.id} title={`${s.label} · ${s.tokens.toLocaleString()} token`}>
            <span className="usage-swatch" style={{ backgroundColor: s.color, backgroundImage: `linear-gradient(135deg, ${usageGradient(s.color).join(",")})` }} aria-hidden />
            <span className="usage-model-name">{s.label}</span>
            <span className="usage-percent">{usagePercent(s.share)}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function UsageTip({ u, byModel, models }: { u: Usage; byModel?: Record<string, number>; models: ModelChoice[] }) {
  const rate = cacheHitRate(u);
  // A service that does not report cache writes (OpenAI's, Devin's) has no such row, rather than a row of dashes.
  const rows: [string, string][] = [
    [t("status.total"), usageTotal(u).toLocaleString()],
    ["In", u.input.toLocaleString()],
    ["Out", u.output.toLocaleString()],
    ...(u.cacheWrite === null ? [] : [["Cache Write", u.cacheWrite.toLocaleString()] as [string, string]]),
    ["Cache Read", u.cacheRead.toLocaleString()],
    [t("status.hit_rate"), rate === null ? UNKNOWN : `${(rate * 100).toFixed(1)}%`],
  ];
  return (
    <div className="tip-lines usage-tip">
      <ModelUsageChart total={usageTotal(u)} byModel={byModel} models={models} />
      {Object.values(byModel ?? {}).reduce((sum, n) => sum + n, 0) < usageTotal(u) && <div className="tip-note">{t("status.unattributed_hint")}</div>}
      <b>{t("status.usage")}</b>
      <dl className="tip-table">
        {rows.map(([k, v]) => (
          <div key={k} className="tip-row">
            <dt>{k}</dt>
            <dd>{v}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

function SpeedTip({ s }: { s: Speed }) {
  const rows: [string, string][] = [
    ["TPS", t("status.tps", { rate: formatSpeed(s.tps) })],
    [t("status.output"), `${s.tokens.toLocaleString()} token`],
    [t("status.model_time"), t("status.seconds", { time: s.seconds.toFixed(1) })],
    ...(s.first === null ? [] : [[t("status.first"), t("status.seconds", { time: s.first.toFixed(1) })] as [string, string]]),
    ...(s.genTps === null ? [] : [[t("status.after_first"), t("status.tps", { rate: formatSpeed(s.genTps) })] as [string, string]]),
  ];
  return (
    <div className="tip-lines">
      <b>{t("status.estimated")}</b>
      <dl className="tip-table">
        {rows.map(([k, v]) => (
          <div key={k} className="tip-row">
            <dt>{k}</dt>
            <dd>{v}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

/** `TPS ≈42.3`: about how many tokens a second the model wrote in the latest turn that can tell (an estimate: the tokens the
 *  engine counted over the time the model had the turn, not a measurement of the stream). Between Context and Token. */
function SpeedText({ s }: { s: Speed | null | undefined }) {
  if (!s) {
    return (
      <Tip text={<div className="tip-lines"><b>{t("status.speed")}</b><div>{t("status.no_speed")}</div></div>} className="speed">
        <span className="k">TPS</span>
        <span className="v">{UNKNOWN}</span>
      </Tip>
    );
  }
  return (
    <Tip text={<SpeedTip s={s} />} className="speed">
      <span className="k">TPS</span>
      <span className="v">≈{formatSpeed(s.tps)}</span>
    </Tip>
  );
}

/** `Token 合计 69K In 0.4K Out 4K`: the whole conversation's cumulative use; hover for the whole breakdown. */
function UsageText({ u, byModel }: { u: Usage | null; byModel?: Record<string, number> }) {
  const models = useStore((s) => s.models);
  if (!u) {
    return (
      <span className="usage">
        <span className="k">Token</span> <span className="v">{UNKNOWN}</span>
      </span>
    );
  }
  return (
    <Tip text={<UsageTip u={u} byModel={byModel} models={models} />} className="usage" interactive>
      <span className="k">{t("status.tokens")}</span>
      <span className="v">{formatCount(usageTotal(u))}</span>
      <span className="k">In</span>
      <span className="v">{formatCount(u.input)}</span>
      <span className="k">Out</span>
      <span className="v">{formatCount(u.output)}</span>
    </Tip>
  );
}

export function StatusBar() {
  const session = useStore(currentSession);
  const notice = useStore((s) => s.notice);
  const disconnected = useStore((s) => s.backendDisconnected);
  return (
    <footer className="statusbar" role="status">
      <div className="st-left">
        {disconnected ? <span className="notice-text">{disconnected}</span> : notice ? (
          <span key={notice.id} className="notice-text">
            <Message value={notice.text} />
          </span>
        ) : session ? (
          <>
            <StateDot mark={session.mark} size={8} />
            <span>{session.mark === "attention" ? t("status.waiting") : session.workingLabel}</span>
          </>
        ) : (
          <span className="muted-text">{t("status.closed")}</span>
        )}
      </div>
      {session && (
        <div className="st-right">
          <ContextMeter c={session.context} />
          <span className="st-sep" aria-hidden />
          <SpeedText s={session.speed} />
          <span className="st-sep" aria-hidden />
          <UsageText u={session.usage} byModel={session.usageModels} />
        </div>
      )}
    </footer>
  );
}
