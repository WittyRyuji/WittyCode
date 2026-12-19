import { t } from "../lib/locale";
import { useEffect, useState } from "react";
import { bridge } from "../bridge-instance";
import { messageOf } from "../lib/errors";
import type { DisplayMessage } from "../../types";
import { Message } from "./Message";
import { GROK_SUBSCRIPTION_SOURCE } from "../lib/models";
import type { GrokAccount } from "../../protocol";
import { useStore } from "../store";
import { ModelVisibility } from "./ModelVisibility";

export function GrokCard() {
  const [account, setAccount] = useState<GrokAccount | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<DisplayMessage>("");
  const hasModels = useStore((s) => s.models.some((m) => m.source === GROK_SUBSCRIPTION_SOURCE));
  const auth = account?.auth;

  useEffect(() => {
    if (busy) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    async function read() {
      try {
        const next = await bridge.grok.account();
        if (!active) return;
        setAccount(next);
        if (next?.auth === "signing-in") timer = setTimeout(read, 750);
      } catch (e) {
        if (active) setError(messageOf(e));
      }
    }
    void read();
    return () => { active = false; clearTimeout(timer); };
  }, [auth, busy, hasModels]);

  const run = async (method: "login" | "reopen" | "cancelLogin" | "logout") => {
    setError("");
    setBusy(true);
    try {
      setAccount(await bridge.grok[method]());
    } catch (e) {
      setError(messageOf(e));
    } finally {
      setBusy(false);
    }
  };

  if (!account) return error ? <p className="pcard-note" role="alert"><Message value={error} /></p> : null;
  const waiting = auth === "signing-in";
  const signedIn = auth === "signed-in";
  return (
    <section className="pcard grok-card">
      <header className="pcard-head">
        <div>
          <h4>{t("grok.subscription")}</h4>
          <div className={`pstate ${signedIn ? "ok" : waiting ? "busy" : account.error ? "warn" : "off"}`}>
            <span className="pdot" />{signedIn ? t("account.signed_in") : waiting ? t("grok.wait") : t("account.signed_out")}
          </div>
        </div>
        <div className="pcard-actions">
          {waiting ? <>
            {account.canOpen && <button type="button" className="btn small" disabled={busy} onClick={() => void run("reopen")}>{t("grok.open")}</button>}
            <button type="button" className="btn small" disabled={busy} onClick={() => void run("cancelLogin")}>{t("common.cancel")}</button>
          </> : signedIn
            ? <button type="button" className="btn small" disabled={busy} onClick={() => void run("logout")}>{t("account.logout")}</button>
            : <button type="button" className="btn primary small" disabled={busy} onClick={() => void run("login")}>{t("grok.login")}</button>}
        </div>
      </header>
      {account.code && <p className="pcard-note">{t("grok.code")}<code className="selectable">{account.code}</code>{t("grok.code_hint")}</p>}
      {(error || account.error) && <p className="pcard-note" role="alert"><Message value={error || account.error} /></p>}
      <p className="pcard-note">{t("grok.intro")}</p>
      {signedIn && <ModelVisibility source={GROK_SUBSCRIPTION_SOURCE} />}
    </section>
  );
}
