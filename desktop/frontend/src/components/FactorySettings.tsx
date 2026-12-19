import { useEffect, useState } from "react";
import { LIVE } from "../mode";
import { liveCall } from "../liveBridge";
import { messageOf } from "../lib/errors";
import { t } from "../lib/locale";
import { useStore } from "../store";
import type { FactoryState } from "../../protocol";
import { Switch } from "./formkit";
import { ModelVisibility } from "./ModelVisibility";

const DEMO: FactoryState = { cli: "missing", cliPath: "", path: "", enabled: false };

/** Factory owns the sign-in; this optional adapter does not read credentials or import Factory's settings. */
export function FactorySettings() {
  const [state, setState] = useState<FactoryState>(DEMO);
  const [busy, setBusy] = useState(false);
  const say = useStore((s) => s.say);
  const load = async (refresh = false) => {
    setBusy(true);
    try {
      const value = LIVE ? await liveCall("factory.account", refresh ? { refresh: true } : {}) : DEMO;
      setState(value);
      if (refresh && value.enabled && value.cli === "found") say(t("factory.refresh"));
    } catch (e) { say(messageOf(e)); }
    finally { setBusy(false); }
  };
  useEffect(() => { void load(); }, []);
  const save = async (enabled: boolean) => {
    setBusy(true);
    try {
      const value = LIVE ? await liveCall("factory.configure", { enabled }) : { ...state, enabled };
      setState(value);
      say(!enabled ? t("factory.disabled") : value.cli === "found" ? t("factory.enabled") : t("factory.missing"));
    } catch (e) { say(messageOf(e)); }
    finally { setBusy(false); }
  };
  const found = state.cli === "found";
  const status = found ? t("factory.detected") : state.path ? t("factory.invalid_path") : t("factory.no_cli");
  return (
    <section className="pcard factory-card">
      <header className="pcard-head"><div><h4>{t("factory.cli")}</h4><div className={`pstate ${found ? "ok" : "off"}`}>{busy ? t("account.checking") : status}</div></div><button type="button" className="btn small" onClick={() => void load(true)} disabled={busy}>{t("common.recheck")}</button></header>
      <p className="pcard-note">{t("factory.credentials")}</p>
      <p className="pcard-note faint">{t("factory.path_hint")}</p>
      <div className="pcard-row"><span>{t("factory.enable")}</span><Switch on={state.enabled} onChange={(on) => void save(on)} label={t("factory.enable_cli")} disabled={busy} /></div>
      <ModelVisibility source="factory" />
      <p className="pcard-note faint">{t("factory.sessions")}</p>
    </section>
  );
}
