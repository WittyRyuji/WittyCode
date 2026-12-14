import { useEffect, useMemo, useState, type ReactNode } from "react";
import { ExternalLink, KeyRound, Loader2, Plus } from "lucide-react";
import { useStore } from "../store";
import { bridge } from "../bridge-instance";
import { apiFormats, providerPresets } from "../lib/vocab";
import { envNamesOf, envVarText } from "../lib/models";
import { messageOf } from "../lib/errors";
import { Message } from "./Message";
import { t } from "../lib/locale";
import { CHATGPT_USAGE_URL, chatgptState } from "../lib/chatgpt";
import type { ApiProvider, DevinAccount, EnvState } from "../../types";
import { Switch } from "./formkit";
import { FactorySettings } from "./FactorySettings";
import { AntigravitySettings } from "./AntigravitySettings";
import { GrokCard } from "./GrokCard";
import { ModelVisibility } from "./ModelVisibility";

function Card({ title, state, tone, children, actions }: { title: string; state: ReactNode; tone: "ok" | "warn" | "off" | "busy"; children?: ReactNode; actions?: ReactNode }) {
  return (
    <section className="pcard">
      <header className="pcard-head">
        <div>
          <h4>{title}</h4>
          <div className={`pstate ${tone}`}>
            <span className="pdot" />
            {state}
          </div>
        </div>
        {actions && <div className="pcard-actions">{actions}</div>}
      </header>
      {children}
    </section>
  );
}

function devinState(d: DevinAccount): { text: ReactNode; tone: "ok" | "warn" | "off" | "busy" } {
  if (d.auth === "checking") return { text: t("account.checking"), tone: "busy" };
  if (d.cli === "missing") return { text: t("account.devin_missing"), tone: "warn" };
  if (d.auth === "signing-in") return { text: t("account.devin_wait"), tone: "busy" };
  if (d.auth === "signed-in") return { text: [t("account.signed_in"), d.email, d.plan].filter(Boolean).join(" · "), tone: "ok" };
  return { text: d.error ? <Message value={d.error} /> : t("account.signed_out"), tone: d.error ? "warn" : "off" };
}

function DevinCard() {
  const { devin: d, devinLogin, devinCancel, devinLogout, devinEnable, recheckDevin } = useStore();
  const st = devinState(d);
  return (
    <Card
      title={t("account.devin")}
      state={st.text}
      tone={st.tone}
      actions={
        // Still asking Devin whether it is signed in: nothing to offer yet.
        d.auth === "checking" ? null : d.cli === "missing" ? (
          <button type="button" className="btn small" onClick={() => void recheckDevin()}>
            {t("common.recheck")}
          </button>
        ) : d.auth === "signed-out" ? (
          <>
            <button type="button" className="btn small" onClick={() => void recheckDevin()}>{t("common.recheck")}</button>
            <button type="button" className="btn primary small" onClick={devinLogin}>{t("account.devin_login")}</button>
          </>
        ) : d.auth === "signing-in" ? (
          <button type="button" className="btn small" onClick={devinCancel}>
            {t("common.cancel")}
          </button>
        ) : (
          <button type="button" className="btn small" onClick={devinLogout}>
            {t("account.logout")}
          </button>
        )
      }
    >
      {d.cli === "missing" && (
        <p className="pcard-note">
          {t("account.devin_run")}<code>devin acp</code>{t("account.devin_install")}
        </p>
      )}
      {d.cli === "found" && d.auth === "signed-out" && (
        <p className="pcard-note">{t("account.devin_auth")}</p>
      )}
      {d.auth === "signing-in" && (
        <p className="pcard-note busy">
          <Loader2 size={14} className="spin" /> {t("account.devin_pick")}
        </p>
      )}
      {d.auth === "signed-in" && (
        <div className="pcard-row">
          <div>
            <div className="field-label">{t("account.devin_menu")}</div>
            <div className="field-hint">{t("account.hide_hint")}</div>
          </div>
          <Switch on={d.enabled} onChange={devinEnable} label={t("account.devin_show")} />
        </div>
      )}
      <ModelVisibility source="devin" />
      {d.cli === "found" && (d.version || d.cliPath) && (
        <div className="pcard-meta">
          {d.version && `devin ${d.version}`}
          {d.version && d.cliPath && " · "}
          {d.cliPath && <span className="selectable">{d.cliPath}</span>}
        </div>
      )}
      <p className="pcard-note faint">{t("account.devin_sessions")}</p>
    </Card>
  );
}

function ChatGPTCard() {
  const { chatgpt: a, chatgptLogin, chatgptCancel, chatgptLogout, chatgptUse, chatgptEnable } = useStore();
  if (!a.available) return null;
  const st = chatgptState(a);
  const signedIn = a.auth === "signed-in";
  return (
    <Card
      title="ChatGPT Plan"
      state={st.text}
      tone={st.tone}
      actions={
        a.auth === "signing-in" ? (
          <button type="button" className="btn small" onClick={chatgptCancel}>
            {t("common.cancel")}
          </button>
        ) : signedIn && a.planEnabled ? (
          <button type="button" className="btn small" onClick={() => void chatgptLogout()}>
            {t("account.logout")}
          </button>
        ) : signedIn ? (
          <button type="button" className="btn primary small" onClick={() => void chatgptLogin({ forceConsent: true })}>
            {t("account.plan_allow")}
          </button>
        ) : (
          <button type="button" className="btn chatgpt-btn small" onClick={() => void chatgptLogin()}>
            {t("chatgpt.brand_continue")}
          </button>
        )
      }
    >
      {!signedIn && a.auth !== "signing-in" && (
        <p className="pcard-note">
          {t("account.plan_intro")}
        </p>
      )}
      {a.auth === "signing-in" && (
        <p className="pcard-note busy">
          <Loader2 size={14} className="spin" /> {t("account.browser_wait")}
        </p>
      )}
      {signedIn && !a.planEnabled && (
        <p className="pcard-note">{t("account.plan_consent")}</p>
      )}
      {signedIn && a.planEnabled && (
        <>
          <div className="pcard-row">
            <div>
              <div className="field-label">{t("account.plan_menu")}</div>
              <div className="field-hint">{t("account.hide_hint")}</div>
            </div>
            <Switch on={a.enabled} onChange={chatgptEnable} label={t("account.plan_show")} />
          </div>
          <p className="pcard-note">
            {t("account.plan_usage")}
            <a className="inline-link" href={CHATGPT_USAGE_URL}>
              {t("chatgpt.brand_manage")}
            </a>
          </p>
        </>
      )}
      {a.accounts.length > 1 && (
        <div className="chatgpt-accounts">
          {a.accounts.map((x) => (
            <div key={x.clientId} className="chatgpt-account">
              <span className="selectable">{x.label}</span>
              <span className="faint">{x.active ? t("account.active") : x.signedIn ? t("account.signed_in") : t("account.logged_out")}</span>
              {!x.active && x.signedIn && (
                <button type="button" className="btn small" onClick={() => void chatgptUse(x.clientId)}>
                  {t("account.use")}
                </button>
              )}
            </div>
          ))}
        </div>
      )}
      {signedIn && (
        <div className="pcard-row">
          <div className="field-hint">{t("account.switch_hint")}</div>
          <button type="button" className="btn small" onClick={() => void chatgptLogin({ add: true })}>
            {t("account.add")}
          </button>
        </div>
      )}
      <ModelVisibility source="chatgpt" />
      <p className="pcard-note faint">
        {t("account.plan_sessions")}
      </p>
    </Card>
  );
}

function ProviderRow({ p, env }: { p: ApiProvider; env?: EnvState }) {
  const { setProviderEdit, testProvider } = useStore.getState();
  const count = p.availableKeys?.length ?? 0;
  const envText: Record<EnvState, string> = { set: t("provider.set"), pending: t("provider.pending_state"), unset: t("provider.unset") };
  const keyText =
    p.keyMode === "env"
      ? t("provider.variable", { name: envVarText(p.keyHint), status: env ? t("provider.variable_state", { state: envText[env] }) : "" })
      : p.keyMode === "inline"
        ? t("provider.plain_warning")
        : p.keyMode === "protected"
          ? t("provider.encrypted", { count: count > 1 ? t("provider.key_count", { count }) : "" })
          : p.kind === "bedrock-converse"
            ? t("provider.aws")
            : t("provider.no_key");
  const keyBad = p.keyMode === "inline" || (p.keyMode === "env" && env === "unset");
  const busy = p.status?.busy;
  return (
    <div className="prov">
      <div className="prov-main">
        <div className="prov-top">
          <span className="prov-name">{p.name}</span>
          <span className="prov-kind">{apiFormats()[p.kind].label}</span>
        </div>
        <div className="prov-url selectable">{p.kind === "bedrock-converse" ? `AWS ${p.bedrock?.region ?? ""}` : p.baseUrl}</div>
        <div className="prov-meta">
          <KeyRound size={12} /> <span className={keyBad ? "warn-text" : ""}>{keyText}</span> · {p.models.length} {t("provider.count_label")}{p.models.map((m) => m.displayName || m.id).join(t("common.list_separator"))}
        </div>
        {p.status && (
          <div className={`prov-status ${p.status.busy ? "busy" : p.status.ok ? "ok" : "bad"}`}>
            {busy ? <Loader2 size={12} className="spin" /> : <span className="pdot" />} {p.status.busy ? t("provider.testing") : <Message value={p.status.text} />}
          </div>
        )}
        <ModelVisibility source={`api:${p.id}`} />
      </div>
      <div className="prov-actions">
        <button type="button" className="btn small" disabled={busy} onClick={() => testProvider(p.id)}>
          {t("common.test")}
        </button>
        <button type="button" className="btn small" onClick={() => setProviderEdit(p.id)}>
          {t("common.edit")}
        </button>
      </div>
    </div>
  );
}

export function ProvidersPage() {
  const providers = useStore((s) => s.providers);
  const setProviderEdit = useStore((s) => s.setProviderEdit);
  const say = useStore((s) => s.say);
  const [envs, setEnvs] = useState<Record<string, EnvState>>({});
  const names = useMemo(() => [...new Set(providers.flatMap((p) => p.keyMode === "env" ? envNamesOf(p.keyHint) : []))], [providers]);
  const providerEnv = (p: ApiProvider): EnvState | undefined => {
    if (p.keyMode !== "env") return undefined;
    const states = envNamesOf(p.keyHint).map((name) => envs[name]);
    return (["unset", "pending", "set"] as const).find((state) => state === "set" ? states.length && states.every((s) => s === state) : states.includes(state));
  };
  useEffect(() => {
    let live = true;
    bridge.providers
      .envStatus(names)
      .then((r) => live && setEnvs(r))
      .catch((error) => say(messageOf(error)));
    return () => {
      live = false;
    };
  }, [names, say]);
  const quick = providerPresets().filter((p) => ["openai", "anthropic", "openrouter", "ollama"].includes(p.id));
  return (
    <div className="providers">
      <ChatGPTCard />
      <DevinCard />
      <GrokCard />
      <FactorySettings />
      <AntigravitySettings />
      <section className="pcard">
        <header className="pcard-head">
          <div>
            <h4>API Provider</h4>
            <div className="pstate off">{providers.length ? t("provider.counts", { providers: providers.length, models: providers.reduce((n, p) => n + p.models.length, 0) }) : t("provider.no_providers")}</div>
          </div>
          <div className="pcard-actions">
            <button type="button" className="btn primary small" onClick={() => setProviderEdit("new")}>
              <Plus size={13} /> {t("provider.add")}
            </button>
          </div>
        </header>
        <p className="pcard-note">{t("provider.intro")}<b>{t("provider.loop")}</b>{t("provider.file")} <code>models.json</code>{t("provider.format")}<code>customModels</code>{t("provider.format_end")}<b>{t("provider.recommend")}</b>{t("provider.alternative")}</p>
        <p className="pcard-note faint">{t("api.credentials")}</p>
        {providers.length === 0 ? (
          <div className="prov-empty">
            <p>{t("provider.quick")}</p>
            <div className="quick">
              {quick.map((p) => (
                <button key={p.id} type="button" className="chip-suggest" onClick={() => setProviderEdit(`new:${p.id}`)}>
                  {p.name}
                </button>
              ))}
            </div>
          </div>
        ) : (
          <div className="provs">
            {providers.map((p) => (
              <ProviderRow key={p.id} p={p} env={providerEnv(p)} />
            ))}
          </div>
        )}
        <div className="pcard-meta">
          <ExternalLink size={12} /> {t("provider.support")}
        </div>
      </section>
    </div>
  );
}
