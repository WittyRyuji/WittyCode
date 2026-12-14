import { useEffect, useState } from "react";
import { version } from "../../package.json";
import { Brain, Brush, Cpu, ExternalLink, FolderOpen, HardDrive, Info, KeyRound, Layers, Minus, Plus, SlidersHorizontal, Sparkles, Trash2, X } from "lucide-react";
import { useStore } from "../store";
import { aboutContact, CODENAME, PROJECT_GITHUB_URL } from "../lib/about";
import { CATALOGS, t } from "../lib/locale";
import { modeChoices, effortLabel, permissionsFor, reasoningChoices } from "../lib/vocab";
import { baseModelForChoice, engineOfSource, planSpeedChoice, unavailablePlanSpeed } from "../lib/models";
import { LIVE } from "../mode";
import { liveCall } from "../liveBridge";
import { messageOf } from "../lib/errors";
import { Message } from "./Message";
import type { FontScale, ThemeChoice } from "../../types";
import type { FactoryState, FollowUp } from "../../protocol";
import { LogoVertical } from "./Brand";
import { COMPACT_AT_MAX, COMPACT_AT_MIN, MASK_AT_MAX, MASK_AT_MIN, MASK_KEEP_MAX, MASK_KEEP_MIN } from "../../page/reducer";
import { Field, Select, Seg, Switch } from "./formkit";
import { buildModelMenu } from "./modelMenu";
import { MemoryPage } from "./MemoryPage";
import { ConnectionsPage } from "./ConnectionsPage";
import { CustomizationPage } from "./CustomizationPage";
import { StepLimitSetting } from "./StepLimitSetting";
import { ReconnectSettings } from "./ReconnectSettings";
import { SoundSettings } from "./SoundSettings";
import { ProviderEditor } from "./ProviderEditor";
import { ProvidersPage } from "./ProvidersPage";
import { FusionSettings } from "./FusionSettings";
import { StorageSettings } from "./StorageSettings";
import type { MenuItem } from "./ui";
import "../styles/settings.css";

const settingsPages = () => [
  { id: "appearance", label: t("settings.appearance"), icon: <Brush size={15} /> },
  { id: "providers", label: t("settings.accounts"), icon: <KeyRound size={15} /> },
  { id: "sessions", label: t("settings.sessions"), icon: <Layers size={15} /> },
  { id: "fusion", label: "Fusion", icon: <Sparkles size={15} /> },
  { id: "customization", label: t("settings.customization"), icon: <SlidersHorizontal size={15} /> },
  { id: "memory", label: t("settings.memory"), icon: <Brain size={15} /> },
  { id: "programs", label: t("settings.programs"), icon: <Cpu size={15} /> },
  { id: "projects", label: t("settings.projects"), icon: <FolderOpen size={15} /> },
  { id: "connections", label: t("settings.plugins"), icon: <Layers size={15} /> },
  { id: "storage", label: t("settings.storage"), icon: <HardDrive size={15} /> },
  { id: "about", label: t("settings.about"), icon: <Info size={15} /> },
];

function AppearancePage() {
  const s = useStore();
  return (
    <>
      <Field label={t("settings.theme")} hint={t("settings.theme_hint")}>
        <Seg<ThemeChoice>
          value={s.themeChoice}
          onChange={s.setTheme}
          options={[
            { id: "system", label: t("settings.system") },
            { id: "light", label: t("settings.light") },
            { id: "dark", label: t("settings.dark") },
          ]}
        />
      </Field>
      <Field label={t("settings.size")} hint={t("settings.size_hint")}>
        <Seg<FontScale>
          value={s.fontScale}
          onChange={s.setFontScale}
          options={[
            { id: "sm", label: t("settings.small") },
            { id: "md", label: t("common.default") },
            { id: "lg", label: t("settings.large") },
          ]}
        />
      </Field>
      <Field label={t("settings.language")} hint={t("settings.language_hint")}>
        <Seg
          value={s.uiLanguage}
          onChange={s.setUiLanguage}
          options={Object.entries(CATALOGS).map(([id, catalog]) => ({ id, label: catalog["language.name"] }))}
        />
      </Field>
    </>
  );
}

function DefaultsPage() {
  const modes = modeChoices();
  const s = useStore();
  const model = baseModelForChoice(s.models, s.defaults.model);
  const unavailable = unavailablePlanSpeed(s.models, s.defaults.model);
  const engine = engineOfSource(model?.source ?? "");
  const levels = permissionsFor(engine);
  const pick = (field: "reasoning" | "autonomy" | "mode", list: { value: string; label: string; hint?: string }[]): MenuItem[] =>
    list.map((o) => ({ id: o.value, label: o.label, description: o.hint, checked: s.defaults[field] === o.value, onSelect: () => s.setDefault(field, o.value) }));
  const none = !!model && model.efforts.length === 0;
  return (
    <>
      <h3 className="settings-section-title">{t("settings.defaults")}</h3>
      <p className="page-note">{t("settings.defaults_hint")}</p>
      <Field label={t("common.model")} hint={unavailable ? t("settings.speed_unavailable") : undefined}>
        <Select
          value={model?.label ?? unavailable ?? s.defaults.model}
          valueSuffix={planSpeedChoice(model, s.defaults.model)?.label}
          minWidth={280}
          items={buildModelMenu({
            models: s.models,
            providers: s.providers,
            devin: s.devin,
            chatgpt: s.chatgpt,
            current: s.defaults.model,
            hidden: s.hiddenModels,
            planSpeeds: "saved",
            onPick: (id) => s.setDefault("model", id),
            onManage: (edit) => s.openSettings("providers", edit),
            onChatGPTLogin: (forceConsent) => void s.chatgptLogin({ forceConsent }),
          })}
        />
      </Field>
      <Field label={t("common.reasoning")} hint={none ? t("settings.no_reasoning") : undefined}>
        <Select value={none ? "—" : effortLabel(s.defaults.reasoning || model?.defaultEffort || "") || "—"} disabled={none} items={pick("reasoning", reasoningChoices(model))} />
      </Field>
      <Field
        label={t("common.permissions")}
        hint={
          engine === "devin" ? t("settings.devin_permissions") : t("settings.full_access")
        }
      >
        <Select value={levels.find((r) => r.value === s.defaults.autonomy)?.label ?? s.defaults.autonomy} items={pick("autonomy", levels)} />
      </Field>
      <Field label={t("common.mode")}>
        <Select value={modes.find((r) => r.value === s.defaults.mode)?.label ?? s.defaults.mode} items={pick("mode", modes)} />
      </Field>
    </>
  );
}

function SessionsPage() {
  const s = useStore();
  return (
    <>
      <div className="sessions-columns">
      <section><DefaultsPage /></section>
      <section>
      <h3 className="settings-section-title">{t("settings.behavior")}</h3>
      <Field
        label={t("settings.enter")}
        hint={t("settings.enter_hint")}
      >
        <Seg<FollowUp>
          value={s.followUp}
          onChange={s.setFollowUp}
          options={[
            { id: "queue", label: t("common.queue") },
            { id: "steer", label: t("common.steer") },
          ]}
        />
      </Field>
      <Field
        label={t("settings.compact")}
        hint={t("settings.compact_hint")}
      >
        <Switch on={s.compactAuto} onChange={s.setCompactAuto} label={t("settings.compact")} />
      </Field>
      {s.compactAuto && (
        <Field
          label={t("settings.compact_at")}
          hint={t("settings.compact_at_hint")}
        >
          <div className="stepper">
            <button type="button" aria-label={t("settings.compact_earlier")} onClick={() => s.setCompactAt(s.compactAt - 5)} disabled={s.compactAt <= COMPACT_AT_MIN}>
              <Minus size={14} />
            </button>
            <span className="num">{s.compactAt}%</span>
            <button type="button" aria-label={t("settings.compact_later")} onClick={() => s.setCompactAt(s.compactAt + 5)} disabled={s.compactAt >= COMPACT_AT_MAX}>
              <Plus size={14} />
            </button>
          </div>
        </Field>
      )}
      <Field
        label={t("settings.mask")}
        hint={t("settings.mask_hint")}
      >
        <Switch on={s.maskAuto} onChange={s.setMaskAuto} label={t("settings.mask")} />
      </Field>
      {s.maskAuto && (
        <>
          <Field label={t("settings.keep")} hint={t("settings.keep_hint")}>
            <div className="stepper">
              <button type="button" aria-label={t("settings.keep_less")} onClick={() => s.setMaskKeep(s.maskKeep - 1)} disabled={s.maskKeep <= MASK_KEEP_MIN}>
                <Minus size={14} />
              </button>
              <span className="num">{s.maskKeep}</span>
              <button type="button" aria-label={t("settings.keep_more")} onClick={() => s.setMaskKeep(s.maskKeep + 1)} disabled={s.maskKeep >= MASK_KEEP_MAX}>
                <Plus size={14} />
              </button>
            </div>
          </Field>
          <Field label={t("settings.mask_at")} hint={t("settings.mask_at_hint")}>
            <div className="stepper">
              <button type="button" aria-label={t("settings.mask_earlier")} onClick={() => s.setMaskAt(s.maskAt - 5)} disabled={s.maskAt <= MASK_AT_MIN}>
                <Minus size={14} />
              </button>
              <span className="num">{s.maskAt}%</span>
              <button type="button" aria-label={t("settings.mask_later")} onClick={() => s.setMaskAt(s.maskAt + 5)} disabled={s.maskAt >= MASK_AT_MAX}>
                <Plus size={14} />
              </button>
            </div>
          </Field>
        </>
      )}
      <StepLimitSetting />
      <Field label={t("settings.max_open")} hint={t("settings.max_open_hint")}>
        <div className="stepper">
          <button type="button" aria-label={t("common.decrease")} onClick={() => s.setMaxOpen(s.maxOpen - 1)} disabled={s.maxOpen <= 1}>
            <Minus size={14} />
          </button>
          <span className="num">{s.maxOpen}</span>
          <button type="button" aria-label={t("common.increase")} onClick={() => s.setMaxOpen(s.maxOpen + 1)} disabled={s.maxOpen >= 16}>
            <Plus size={14} />
          </button>
        </div>
      </Field>
      </section>
      </div>
      <ReconnectSettings />
      <SoundSettings />
    </>
  );
}

/** A program WittyCode starts: found automatically, or a path the user gives. The typed path is saved when the field
 *  is left (or on Enter), not on every key: changing it makes Python look for the program again. */
function ProgramPath({ label, autoHint, found, path, onPath, browse, pending, redetect }: { label: string; autoHint: string; found: string; path: string; onPath: (p: string) => void; browse?: () => void; pending?: boolean; redetect?: () => void }) {
  const [custom, setCustom] = useState(path !== "");
  const [draft, setDraft] = useState(path);
  useEffect(() => setDraft(path), [path]);
  const auto = path === "" && !custom;
  const commit = (value: string) => !pending && value.trim() !== path && onPath(value.trim());
  return (
    <>
      <Field label={label} hint={auto ? autoHint : t("program.custom_hint")}>
        <Seg
          value={auto ? "auto" : "custom"}
          disabled={pending}
          onChange={(v) => {
            if (v === (auto ? "auto" : "custom")) {
              if (v === "auto") redetect?.();
              return;
            }
            setCustom(v === "custom");
            if (v === "custom") setDraft(found);
            if (v === "auto" || found !== path) onPath(v === "auto" ? "" : found);
          }}
          options={[
            { id: "auto", label: t("program.detect") },
            { id: "custom", label: t("program.custom") },
          ]}
        />
      </Field>
      <div className="pathbox selectable">{pending ? t("program.detecting") : (auto ? found : path) || t("program.missing")}</div>
      {!auto && (
        <div className="row-btns">
          <input
            className="textin selectable"
            value={draft}
            readOnly={pending}
            onChange={(e) => setDraft(e.target.value)}
            onBlur={(e) => {
              // Switching modes takes precedence over saving the draft on blur.
              const card = e.currentTarget.closest(".program-path");
              if (e.relatedTarget !== card?.querySelector(".segc button:first-child")) commit(e.currentTarget.value);
            }}
            onKeyDown={(e) => e.key === "Enter" && !e.nativeEvent.isComposing && commit(e.currentTarget.value)}
            aria-label={t("program.path", { label })}
          />
          {browse && (
            <button type="button" className="btn" onClick={browse}>
              {t("common.browse")}
            </button>
          )}
        </div>
      )}
    </>
  );
}

function FactoryProgramPath() {
  const [state, setState] = useState<Pick<FactoryState, "path" | "cliPath">>({ path: "", cliPath: "" });
  const [pending, setPending] = useState(LIVE);
  const say = useStore((s) => s.say);
  const update = async (path?: string, refresh = false) => {
    setPending(true);
    try {
      const value = LIVE
        ? path === undefined ? await liveCall("factory.account", { refresh }) : await liveCall("factory.configure", { path })
        : { ...state, path: path ?? state.path };
      setState(value);
    } catch (e) { say(messageOf(e)); }
    finally { setPending(false); }
  };
  useEffect(() => { void update(); }, []);
  return (
    <section className="pcard program-path factory-program">
      <ProgramPath label={t("program.factory")} autoHint={t("program.factory_hint")} found={state.cliPath} path={state.path} pending={pending} onPath={(path) => void update(path)} redetect={() => void update(undefined, true)} />
    </section>
  );
}

function ProgramsPage() {
  const s = useStore();
  return (
    <div className="programs">
      <p className="page-note">{t("program.intro")}</p>
      <FactoryProgramPath />
      <section className="pcard program-path devin-program">
        <ProgramPath label={t("program.devin")} autoHint={t("program.devin_hint")} found={s.devin.cliPath ?? ""} path={s.devinPath} onPath={s.setDevinPath} />
      </section>
      <p className="page-note">{t("program.restart_hint")}</p>
    </div>
  );
}

function ProjectsPage() {
  const s = useStore();
  return (
    <>
      <p className="page-note">{t("projects.intro")}</p>
      <div className="plist">
        {s.projects.map((p) => (
          <div key={p.id} className="prow">
            <div className="prow-text">
              <div className="pname">{p.name}</div>
              <div className="ppath selectable">{p.path}</div>
            </div>
            <button type="button" className="icon-btn" aria-label={t("projects.remove", { name: p.name })} title={t("projects.remove_hint")} onClick={() => s.removeProject(p.id)}>
              <Trash2 size={15} />
            </button>
          </div>
        ))}
        {s.projects.length === 0 && <div className="snote">{t("projects.empty")}</div>}
      </div>
      <div className="row-btns">
        <button type="button" className="btn" onClick={s.addProject}>
          {t("projects.add")}
        </button>
      </div>
    </>
  );
}

const shortcuts = (): [string, string][] => [
  ["Enter", t("shortcut.enter")],
  ["Ctrl+Enter", t("shortcut.steer")],
  ["Shift+Enter", t("shortcut.line")],
  ["Esc", t("shortcut.stop")],
  ["Ctrl+N", t("shortcut.new")],
  ["Ctrl+O", t("shortcut.add")],
  ["Ctrl+W", t("shortcut.close")],
  ["Ctrl+L", t("shortcut.focus")],
  ["Ctrl+B", t("shortcut.sidebar")],
  ["Ctrl+End", t("shortcut.latest")],
  ["Ctrl+,", t("common.settings")],
  ["F5", t("shortcut.refresh")],
];

function ShortcutsPage() {
  return (
    <div className="shortcuts">
      {shortcuts().map(([k, v]) => (
        <div key={k} className="sc">
          <kbd>{k}</kbd>
          <span>{v}</span>
        </div>
      ))}
    </div>
  );
}

function AboutLink({ text, href, action }: { text: string; href: string; action: string }) {
  return (
    <b className="about-link">
      {/* Keep the value outside the anchor so mouse selection never opens the link. */}
      <span className="about-link-text selectable">{text}</span>
      <a className="icon-btn" href={href} aria-label={action} title={action}>
        <ExternalLink size={14} aria-hidden />
      </a>
    </b>
  );
}

function AboutPage() {
  const say = useStore((s) => s.say);
  const logFolder = useStore((s) => s.logFolder);
  const contact = aboutContact(import.meta.env.VITE_WITTYCODE_CONTACT_EMAIL);
  const buildId = window.wittycode?.buildId;
  return (
    <>
    <div className="about">
      <LogoVertical width={132} />
      <div className="about-text">
        <h3>WittyCode</h3>
        <p className="muted-text">{t("about.description")}</p>
        <div className="kvs">
          <div>
            <span>{t("about.version")}</span>
            <b>{`${version} ${CODENAME}`}</b>
          </div>
          {buildId && (
            <div>
              <span>{t("about.build")}</span>
              <b className="selectable">{buildId}</b>
            </div>
          )}
          <div>
            <span>{t("about.contact")}</span>
            <AboutLink {...contact} action={t("about.open_contact")} />
          </div>
          <div>
            <span>{t("about.github")}</span>
            <AboutLink text={PROJECT_GITHUB_URL} href={PROJECT_GITHUB_URL} action={t("about.open_github")} />
          </div>
          <div>
            <span>{t("about.logs")}</span>
            <b className="selectable">{logFolder}</b>
          </div>
        </div>
        {!LIVE && (
          <div className="row-btns">
            <button type="button" className="btn" onClick={() => say(t("about.logs_demo"))}>
              {t("about.open_logs")}
            </button>
          </div>
        )}
      </div>
    </div>
    <h3 className="settings-section-title">{t("about.shortcuts")}</h3>
    <ShortcutsPage />
    </>
  );
}

export function SettingsHost() {
  const page = useStore((s) => s.settingsPage);
  const notice = useStore((s) => s.notice);
  const editing = useStore((s) => s.providerEdit);
  const saving = useStore((s) => s.settingsSaving);
  const open = useStore((s) => s.openSettings);
  // (what agents wrote that the user has not looked at, and the suggestions that wait for the user's word)
  const unseen = useStore((s) => s.memory.unseen + s.memory.pending);
  useEffect(() => {
    if (!page) return;
    // Esc first leaves the provider editor, then the settings.
    const key = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || useStore.getState().dialog) return;
      if (useStore.getState().providerEdit) useStore.getState().setProviderEdit(null);
      else open(null);
    };
    document.addEventListener("keydown", key);
    return () => document.removeEventListener("keydown", key);
  }, [page, open]);
  if (!page) return null;
  const target = page === "defaults" ? "sessions" : page === "shortcuts" ? "about" : page;
  const pages = settingsPages();
  const current = pages.find((p) => p.id === target) ?? pages[0]!;
  return (
    <div className="scrim" onMouseDown={(e) => e.target === e.currentTarget && open(null)}>
      <div className="settings" role="dialog" aria-modal="true" aria-label={t("common.settings")}>
        <nav className="settings-nav">
          <div className="settings-title">{t("common.settings")}</div>
          {pages.map((p) => (
            <button key={p.id} type="button" className={`snav${p.id === current.id ? " on" : ""}`} aria-current={p.id === current.id} disabled={saving} onClick={() => open(p.id)}>
              {p.icon}
              {p.label}
              {p.id === "memory" && unseen > 0 && (
                <span className="snav-badge" aria-label={t("settings.new_notes", { unseen })}>
                  {unseen}
                </span>
              )}
            </button>
          ))}
          <div className="settings-foot">{saving ? t("settings.saving") : <>{t("settings.autosave")}<br />{t("settings.confirm")}</>}</div>
        </nav>
        <section className="settings-body">
          <header>
            <h2>{current.label}</h2>
            <button type="button" className="icon-btn" aria-label={t("common.close")} disabled={saving} onClick={() => open(null)}>
              <X size={16} />
            </button>
          </header>
          {notice && typeof notice.text !== "string" && <div className="settings-error" role="alert"><Message value={notice.text} /></div>}
          <div className="settings-scroll">
            {current.id === "appearance" && <AppearancePage />}
            {current.id === "providers" && (editing ? <ProviderEditor key={editing} editId={editing} /> : <ProvidersPage />)}
            {current.id === "sessions" && <SessionsPage />}
            {current.id === "fusion" && <FusionSettings />}
            {current.id === "customization" && <CustomizationPage />}
            {current.id === "memory" && <MemoryPage />}
            {current.id === "programs" && <ProgramsPage />}
            {current.id === "projects" && <ProjectsPage />}
            {current.id === "about" && <AboutPage />}
            {current.id === "connections" && <ConnectionsPage />}
            {current.id === "storage" && <StorageSettings />}
          </div>
        </section>
      </div>
    </div>
  );
}
