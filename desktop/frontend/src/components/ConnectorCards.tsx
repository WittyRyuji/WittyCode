import { t } from "../lib/locale";
import { useCallback, useEffect, useRef, useState } from "react";
import { LIVE } from "../mode";
import { liveCall } from "../liveBridge";
import { messageOf } from "../lib/errors";
import type { DisplayMessage } from "../../types";
import { Message } from "./Message";
import { useStore } from "../store";
import type { ConnectorView } from "../../protocol";
import { Switch } from "./formkit";

const DEMO: ConnectorView[] = [
  { id: "github", name: "GitHub", clientId: "", clientSecretEnv: "", port: 8766, enabled: false, connected: false, signingIn: false, available: true, userCode: "", scopes: "repo read:user", helpUrl: "https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/authorizing-oauth-apps", callbackUrl: "http://127.0.0.1:8766/oauth/callback" },
  { id: "google-workspace", name: "Google Workspace", clientId: "", clientSecretEnv: "", port: 8767, enabled: false, connected: false, signingIn: false, available: true, userCode: "", get scopes() { return t("connector.read_only"); }, helpUrl: "https://developers.google.com/identity/protocols/oauth2/native-app", callbackUrl: "http://127.0.0.1:8767/" },
];

function ConnectorCard({ view, update, refresh }: { view: ConnectorView; update: (rows: ConnectorView[]) => void; refresh: () => Promise<void> }) {
  const [action, setAction] = useState("");
  const [error, setError] = useState<DisplayMessage>("");
  const waiting = action === "login" || view.signingIn;
  const busy = !!action || waiting;
  useEffect(() => {
    if (!waiting || !LIVE) return;
    const timer = window.setInterval(() => void refresh(), 500);
    return () => window.clearInterval(timer);
  }, [waiting, refresh]);
  const configure = async (enabled: boolean) => {
    setAction("save"); setError("");
    try {
      update(LIVE ? await liveCall("connectors.configure", { provider: view.id, config: { enabled } }) : DEMO.map((r) => r.id === view.id ? Object.assign(r, { enabled }) : r));
    } catch (e) { setError(messageOf(e)); }
    finally { setAction(""); }
  };
  const act = async (name: "login" | "cancel" | "disconnect") => {
    setAction(name); setError("");
    try {
      const result = LIVE ? await liveCall(`connectors.${name}`, { provider: view.id }) : DEMO.map((r) => r.id === view.id ? Object.assign(r, { connected: name === "login", enabled: name === "login" }) : r);
      update(result);
    } catch (e) { setError(messageOf(e)); }
    finally { setAction(""); }
  };
  const disconnect = () => useStore.getState().openDialog({ title: t("connector.disconnect_title", { name: view.name }), body: t("connector.disconnect_hint"), confirmLabel: t("connector.disconnect"), danger: true, onConfirm: () => void act("disconnect") });
  return <section className="connector-card" data-connector={view.id}>
    <header><div><b>{view.name}</b><span className="connection-state">{waiting ? t("connector.wait") : view.connected ? view.enabled ? t("connector.on") : t("connector.off") : t("connector.not_connected")}</span></div><Switch on={view.connected && view.enabled} label={t("connector.enable", { name: view.name })} disabled={busy || !view.connected} onChange={(enabled) => void configure(enabled)} /></header>
    <p className="page-note">{view.id === "github" ? t("connector.github") : t("connector.google")}</p>
    {view.userCode && <p className="page-note" role="status">{t("connector.visit")} <a href="https://github.com/login/device" target="_blank" rel="noreferrer">{t("connector.github_page")}</a>{t("connector.code")}<strong className="selectable">{view.userCode}</strong></p>}
    {!view.available && !waiting && <p className="page-note">{t("connector.unavailable")}</p>}
    {error && <p className="connection-error" role="alert"><Message value={error} /></p>}
    <div className="row-btns">{waiting ? <button type="button" className="btn" disabled={action === "cancel"} onClick={() => void act("cancel")}>{t("connector.cancel")}</button> : <><button type="button" className="btn primary" disabled={busy || !view.available} onClick={() => void act("login")}>{view.connected ? t("connector.reauthorize") : t("connector.connect")}</button>{view.connected && <button type="button" className="btn" disabled={busy} onClick={disconnect}>{t("connector.disconnect")}</button>}</>}</div>
  </section>;
}

export function ConnectorCards() {
  const [rows, setRows] = useState<ConnectorView[]>([]);
  const [error, setError] = useState<DisplayMessage>("");
  const revision = useRef(0);
  const loading = useRef(false);
  const update = useCallback((next: ConnectorView[]) => { revision.current++; setRows(next); setError(""); }, []);
  const load = useCallback(async () => {
    if (loading.current) return;
    loading.current = true;
    const before = revision.current;
    try {
      const next = LIVE ? await liveCall("connectors.list") : DEMO.map((r) => ({ ...r }));
      if (revision.current === before) { setRows(next); setError(""); }
    } catch (e) { if (revision.current === before) setError(messageOf(e)); }
    finally { loading.current = false; }
  }, []);
  useEffect(() => { void load(); }, [load]);
  return <div className="connector-cards">{error && <p role="alert" className="connection-error"><Message value={error} /><button type="button" className="btn small" onClick={() => void load()}>{t("common.retry")}</button></p>}{rows.map((row) => <ConnectorCard key={row.id} view={row} update={update} refresh={load} />)}<p className="page-note">{t("connector.credentials")}</p></div>;
}
