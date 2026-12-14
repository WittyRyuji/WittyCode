import { t } from "../lib/locale";
import { useEffect, useState } from "react";
import { LIVE } from "../mode";
import { liveCall } from "../liveBridge";
import { messageOf } from "../lib/errors";
import type { DisplayMessage } from "../../types";
import { Message } from "./Message";
import { useStore } from "../store";
import type { Language, RulesDocument } from "../../protocol";
import { Field, Seg } from "./formkit";

export function CustomizationPage() {
  const s = useStore();
  const [project, setProject] = useState("");
  const [document, setDocument] = useState<RulesDocument | null>(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<DisplayMessage>("");
  const [saved, setSaved] = useState(false);
  const dirty = document !== null && text !== document.text;
  useEffect(() => { useStore.getState().setSettingsDirty(dirty); return () => useStore.getState().setSettingsDirty(false); }, [dirty]);
  const load = async (scope: string) => {
    setBusy(true); setError(""); setSaved(false); setDocument(null);
    try {
      const value = LIVE ? await liveCall("customization.read", { projectId: scope }) : { path: `${scope || "C:\\Users\\me\\AppData\\Roaming\\WittyCode\\customization"}\\AGENTS.md`, text: "", revision: "demo", exists: false };
      setDocument(value); setText(value.text);
    } catch (e) { setError(messageOf(e)); }
    finally { setBusy(false); }
  };
  useEffect(() => { void load(project); }, [project]);
  const save = async () => {
    if (!document) return;
    useStore.getState().setSettingsSaving(true);
    setBusy(true); setError(""); setSaved(false);
    try {
      const value = LIVE ? await liveCall("customization.save", { projectId: project, text, revision: document.revision }) : { ...document, text, exists: true };
      setDocument(value); setText(value.text); setSaved(true);
    } catch (e) { setError(messageOf(e)); }
    finally { useStore.getState().setSettingsSaving(false); setBusy(false); }
  };
  const changeScope = (value: string) => {
    if (!dirty) return setProject(value);
    s.openDialog({ title: t("dialog.discard"), body: t("rules.unsaved"), confirmLabel: t("rules.switch"), danger: true, onConfirm: () => setProject(value) });
  };
  const options = [{ id: "auto" as const, label: t("rules.follow") }, { id: "zh-CN" as const, label: t("rules.chinese") }, { id: "en" as const, label: "English" }];
  return <div className="customization-page">
    <Field label={t("rules.reply")}><Seg<Language> value={s.answerLanguage} options={options} onChange={(v) => s.setLanguage("answerLanguage", v)} /></Field>
    <Field label={t("rules.thinking")} hint={t("rules.language_hint")}><Seg<Language> value={s.thinkingLanguage} options={options} onChange={(v) => s.setLanguage("thinkingLanguage", v)} /></Field>
    <h3 className="settings-section-title">AGENTS.md</h3>
    <div className="connection-toolbar"><label>{t("connections.scope")} <select className="selectbox" aria-label={t("rules.scope")} value={project} disabled={busy} onChange={(e) => changeScope(e.target.value)}><option value="">{t("rules.global")}</option>{s.projects.map((p) => <option value={p.path} key={p.id}>{p.name}</option>)}</select></label><button type="button" className="btn small" disabled={busy} onClick={() => dirty ? s.openDialog({ title: t("rules.reload_title"), body: t("rules.discard_hint"), confirmLabel: t("rules.discard_reload"), danger: true, onConfirm: () => void load(project) }) : void load(project)}>{t("rules.reload")}</button></div>
    <p className="page-note">{t("rules.priority")}</p>
    {document && <><div className="pathbox selectable">{document.path}</div><textarea className="rules-editor selectable" aria-label={t("rules.content")} value={text} disabled={busy} onChange={(e) => setText(e.target.value)} spellCheck={false} /><div className="row-btns"><button type="button" className="btn primary" disabled={busy || !dirty} onClick={() => void save()}>{t("rules.save")}</button>{dirty && <span className="field-hint">{t("rules.dirty")}</span>}</div></>}
    {error && <p role="alert" className="connection-error"><Message value={error} /></p>}{saved && <p role="status" className="connection-result">{t("rules.saved")}</p>}
  </div>;
}
