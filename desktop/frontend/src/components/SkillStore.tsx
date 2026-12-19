import { t } from "../lib/locale";
import { useEffect, useRef, useState } from "react";
import { AudioLines, Code2, FileText, Globe, Image, Palette, Puzzle, Sheet } from "lucide-react";
import { skillIconKind } from "../lib/skillIcons";
import { LIVE } from "../mode";
import { liveCall } from "../liveBridge";
import { messageOf } from "../lib/errors";
import type { DisplayMessage } from "../../types";
import { Message } from "./Message";
import { useStore } from "../store";
import type { MarketSkill, SkillInstallPreview, SkillSource } from "../../protocol";

const SKILL_ICONS = { document: FileText, table: Sheet, design: Palette, image: Image, browser: Globe, audio: AudioLines, code: Code2, skill: Puzzle };

function SkillIcon({ name }: { name: string }) {
  const kind = skillIconKind(name);
  const Icon = SKILL_ICONS[kind];
  return <span className="skill-icon" data-kind={kind} aria-hidden="true"><Icon size={22} strokeWidth={1.6} /></span>;
}

export function SkillStore({ onInstalled }: { onInstalled: () => void }) {
  const [source, setSource] = useState<SkillSource>("openai");
  const [items, setItems] = useState<MarketSkill[]>([]);
  const [query, setQuery] = useState("");
  const [preview, setPreview] = useState<SkillInstallPreview | null>(null);
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<DisplayMessage>("");
  const [notice, setNote] = useState<string | { name: string; existing: boolean; automatic: boolean }>("");
  const pending = useRef<string | null>(null);
  const alive = useRef(true);
  const load = async (refresh = false) => {
    setBusy(true); setError("");
    try {
      const result = LIVE ? await liveCall("marketplace.list", { source, refresh }) : { items: ["pdf", "playwright", "screenshot"].map((name) => ({ name, source, commit: "0".repeat(40), url: "https://github.com/" + (source === "openai" ? "openai/skills" : "anthropics/skills"), installed: false })), warning: "shop.demo" };
      setItems(result.items); setNote(result.warning);
    } catch (e) { setError(messageOf(e)); }
    finally { setBusy(false); }
  };
  useEffect(() => { void load(); }, [source]);
  useEffect(() => { alive.current = true; return () => { alive.current = false; if (LIVE && pending.current) void liveCall("marketplace.cancel", { preview: pending.current }).catch(() => undefined); }; }, []);
  const inspect = async (item: MarketSkill) => {
    setBusy(true); setError(""); setNote(""); setConfirmed(false);
    try {
      const result = LIVE ? await liveCall("marketplace.preview", { source, name: item.name }) : { ...item, preview: "demo", description: t("shop.public"), license: t("shop.license_hint"), licenseText: "", files: 3 };
      if (!alive.current) { if (LIVE) await liveCall("marketplace.cancel", { preview: result.preview }); return; }
      pending.current = result.preview; setPreview(result);
    } catch (e) { setError(messageOf(e)); }
    finally { setBusy(false); }
  };
  const cancel = async () => {
    if (!preview) return;
    setBusy(true); setError("");
    try { if (LIVE) await liveCall("marketplace.cancel", { preview: preview.preview }); pending.current = null; setPreview(null); }
    catch (e) { setError(messageOf(e)); }
    finally { setBusy(false); }
  };
  const install = async () => {
    if (!preview || !confirmed) return;
    setBusy(true); setError(""); pending.current = null;
    try {
      if (LIVE) await liveCall("marketplace.install", { preview: preview.preview, confirmed: true });
      setItems((rows) => rows.map((r) => r.name === preview.name ? { ...r, installed: true, active: true } : r));
      const name = preview.skillName || preview.name;
      setNote({ name, existing: !!preview.existing, automatic: preview.userInvocable === false });
      useStore.getState().refreshSkills(useStore.getState().currentId ?? undefined);
      setPreview(null); onInstalled();
    } catch (e) { pending.current = preview.preview; setError(messageOf(e)); }
    finally { setBusy(false); }
  };
  let note = "";
  if (typeof notice === "string") note = notice && t(notice);
  else {
    const { name, existing, automatic } = notice;
    const result = t(existing ? "shop.enabled" : "shop.installed", { name });
    note = automatic ? t("shop.automatic", { result }) : t("shop.invoke", { result, name });
  }
  return <div className="skill-store">
    <p className="page-note">{t("shop.intro")}</p>
    <div className="connection-toolbar"><div className="segc">{(["openai", "anthropic"] as const).map((id) => <button type="button" key={id} className={source === id ? "on" : ""} disabled={busy || !!preview} onClick={() => { setSource(id); setItems([]); setQuery(""); }}>{id === "openai" ? "OpenAI" : "Anthropic"}</button>)}</div><button type="button" className="btn small" disabled={busy || !!preview} onClick={() => void load(true)}>{t("shop.refresh")}</button></div>
    {error && <p role="alert" className="connection-error"><Message value={error} /></p>}{note && <p role="status" className="connection-result">{note}</p>}
    {busy && <p className="snote" role="status">{t("shop.busy")}</p>}
    {preview ? <section className="connection-preview"><h4 className="skill-preview-title"><SkillIcon name={preview.name} />{preview.existing ? t("common.enable") : t("shop.install")} {preview.name}</h4><p>{preview.description}</p><a href={preview.url} target="_blank" rel="noreferrer">{t("shop.directory")}</a><p className="field-hint">{preview.existing ? t("shop.local") : t("shop.pinned", { revision: preview.commit.slice(0, 12) })} · {preview.files} {t("shop.files")}</p><p>{preview.license || t("shop.check_license")}</p>{preview.licenseText && <details><summary>{t("shop.license")}</summary><pre className="skill-license selectable">{preview.licenseText}</pre></details>}<label className="connection-consent"><input type="checkbox" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} />{t("shop.accept")}</label><div className="row-btns"><button type="button" className="btn primary" disabled={busy || !confirmed} onClick={() => void install()}>{preview.existing ? t("shop.confirm_enable") : t("shop.confirm_install")}</button><button type="button" className="btn" disabled={busy} onClick={() => void cancel()}>{t("common.cancel")}</button></div></section> : <><input className="textin selectable skill-search" aria-label={t("shop.search")} placeholder={t("shop.placeholder")} value={query} onChange={(e) => setQuery(e.target.value)} /><div className="skill-catalog">{items.filter((i) => i.name.toLowerCase().includes(query.toLowerCase())).map((item) => <section className="skill-card" key={item.name}><SkillIcon name={item.name} /><b>{item.name}</b><button type="button" className="btn small" disabled={busy || (item.installed && item.active !== false)} onClick={() => void inspect(item)}>{item.installed ? item.active === false ? t("shop.enable") : t("shop.present") : t("shop.install_action")}</button></section>)}</div>{!busy && !items.length && <p className="snote">{t("shop.unavailable")}</p>}</>}
  </div>;
}
