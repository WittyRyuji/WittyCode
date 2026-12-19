import { useEffect, useState } from "react";
import type { AntigravityState, Calls } from "../../protocol";
import { messageOf } from "../lib/errors";
import { Message } from "./Message";
import { t } from "../lib/locale";
import { liveCall } from "../liveBridge";
import { LIVE } from "../mode";
import { useStore } from "../store";
import { Field, Switch, TextInput } from "./formkit";
import { ModelVisibility } from "./ModelVisibility";

const EMPTY: AntigravityState = { cli: "missing", cliPath: "", path: "", enabled: false, version: "", acp: null, auth: "unknown", loginCommand: "agy acp --login" };

export function AntigravitySettings() {
  const [state, setState] = useState<AntigravityState>(EMPTY);
  const [path, setPath] = useState("");
  const [busy, setBusy] = useState(false);
  const say = useStore((s) => s.say);
  const load = async (refresh = false) => {
    setBusy(true);
    try {
      const next = LIVE ? await liveCall("antigravity.account", { refresh }) : EMPTY;
      setState(next);
      setPath(next.path);
    } catch (error) { say(messageOf(error)); }
    finally { setBusy(false); }
  };
  useEffect(() => { void load(); }, []);
  const configure = async (changes: Calls["antigravity.configure"]["params"]) => {
    setBusy(true);
    try {
      const next = LIVE ? await liveCall("antigravity.configure", changes) : { ...state, ...changes };
      setState(next);
      setPath(next.path);
    } catch (error) { say(messageOf(error)); }
    finally { setBusy(false); }
  };
  const found = state.cli === "found";
  const status = !found ? "antigravity.missing" : state.auth === "signed-out" ? "antigravity.auth_required" : "antigravity.found";
  return (
    <section className="pcard antigravity-card">
      <header className="pcard-head">
        <div><h4>{t("antigravity.title")}</h4><div className={`pstate ${found ? "ok" : "off"}`}>{busy ? t("antigravity.detecting") : t(status)}</div></div>
        <button type="button" className="btn small" disabled={busy} onClick={() => void load(true)}>{t("antigravity.refresh")}</button>
      </header>
      <p className="pcard-note">{t("antigravity.description")}</p>
      <p className="pcard-note">{t("antigravity.login")} <code>{state.loginCommand}</code></p>
      <p className="pcard-note faint">{t("antigravity.credentials")}</p>
      <Field label={t("antigravity.path")} hint={state.cliPath || t("antigravity.auto_detect")}>
        <TextInput label={t("antigravity.path")} value={path} onChange={setPath} placeholder={t("antigravity.auto_detect")} mono onEnter={() => void configure({ path })} />
        <button type="button" className="btn small" disabled={busy} onClick={() => void configure({ path })}>{t("antigravity.save")}</button>
      </Field>
      <Field label={t("antigravity.version")}><span>{state.version || t("antigravity.version_unknown")}</span></Field>
      <Field label={t("antigravity.acp")}><span>{t(state.acp === null ? "antigravity.acp_unknown" : state.acp ? "antigravity.acp_found" : "antigravity.acp_failed")}</span></Field>
      <Field label={t("antigravity.enable")}><Switch on={state.enabled} onChange={(enabled) => void configure({ enabled })} label={t("antigravity.enable")} disabled={busy} /></Field>
      {state.error && <p className="pcard-note"><Message value={state.error} /></p>}
      <ModelVisibility source="antigravity" />
      <p className="pcard-note faint">{t("antigravity.native_permissions")}</p>
    </section>
  );
}
