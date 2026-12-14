import { t } from "../lib/locale";
import { useState } from "react";
import { LIVE } from "../mode";
import { liveCall } from "../liveBridge";
import { messageOf } from "../lib/errors";
import type { DisplayMessage } from "../../types";
import { Message } from "./Message";
import { Field } from "./formkit";

const STDIO = '[mcp_servers.demo]\ncommand = "npx"\nargs = ["-y", "your-mcp-package"]\n# env_vars = ["YOUR_SERVICE_TOKEN"]';
const HTTP = '[mcp_servers.demo]\nurl = "https://mcp.example.com/mcp"\n# bearer_token_env_var = "YOUR_SERVICE_TOKEN"\n# [mcp_servers.demo.env_http_headers]\n# "X-Service-Key" = "YOUR_SERVICE_KEY"';

export function AddMcp({ projectId, onDone, onCancel }: { projectId: string; onDone: () => void; onCancel: () => void }) {
  const [name, setName] = useState("");
  const [text, setText] = useState(STDIO);
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<DisplayMessage>("");
  const save = async () => {
    setBusy(true); setError("");
    try {
      if (LIVE) await liveCall("connections.addMcp", { projectId, name: name.trim(), configText: text, confirmed });
      onDone();
    } catch (e) { setError(messageOf(e)); }
    finally { setBusy(false); }
  };
  return <section className="connection-editor">
    <h4>{t("mcp.add")}</h4>
    <p className="field-hint">{t("mcp.paste")}</p>
    <Field label={t("common.name")} hint={t("mcp.name_hint")}><input className="textin selectable" aria-label={t("mcp.name")} placeholder="demo" value={name} onChange={(e) => setName(e.target.value)} /></Field>
    <div className="row-btns"><button type="button" className="btn small" disabled={busy} onClick={() => { setText(STDIO); setConfirmed(false); }}>{t("mcp.stdio")}</button><button type="button" className="btn small" disabled={busy} onClick={() => { setText(HTTP); setConfirmed(false); }}>{t("mcp.http")}</button></div>
    <textarea className="rules-editor selectable" aria-label={t("mcp.config")} value={text} disabled={busy} onChange={(e) => { setText(e.target.value); setConfirmed(false); }} spellCheck={false} />
    <p className="field-hint">{t("mcp.credentials")}</p>
    <label className="connection-consent"><input type="checkbox" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} />{t("mcp.trust")}</label>
    {error && <p className="connection-error" role="alert"><Message value={error} /></p>}
    <div className="row-btns"><button type="button" className="btn primary" disabled={busy || !confirmed || !text.trim()} onClick={() => void save()}>{t("mcp.commit")}</button><button type="button" className="btn" disabled={busy} onClick={onCancel}>{t("common.cancel")}</button></div>
  </section>;
}
