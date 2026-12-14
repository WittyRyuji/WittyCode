import type { ApiProvider, Engine, ModelChoice, Session } from "../../types";
import { ownEngine, runtimeEngine, runtimeSource, sourceOf } from "./sources.ts";
import { t } from "./locale.ts";

/** A model's source and its runtime engine are separate identities. */
export const engineOfSource = (source: string): Engine => sourceOf(source)?.engine ?? ownEngine();

export const GROK_SUBSCRIPTION_SOURCE = "api:grok-subscription";

/** Billing/source labels never infer a ChatGPT Plan from the own-loop engine alone. */
export const engineLabel = (source: string): string => t(sourceOf(source)?.labelKey ?? "source.unknown");
export const runtimeEngineLabel = (engine: Engine): string => t(runtimeSource(engine)?.engineLabelKey ?? "source.unknown");

export function planSpeedChoice(model: ModelChoice | undefined, id: string) {
  return model?.source === "chatgpt" ? model.speedChoices?.find((choice) => choice.id === id || choice.modelId === id) : undefined;
}

export function baseModelForChoice(models: ModelChoice[], id: string): ModelChoice | undefined {
  return models.find((m) => m.id === id || planSpeedChoice(m, id));
}

export function findModel(models: ModelChoice[], id: string): ModelChoice | undefined {
  const model = baseModelForChoice(models, id);
  if (!model || model.id === id) return model;
  const { speedChoices: _choices, ...base } = model;
  const speed = planSpeedChoice(model, id);
  return speed && { ...base, id, label: `${base.label} ${speed.label}` };
}

export function savedPlanSpeed(id: string) {
  const match = /^(chatgpt:[^:@]+)@(priority|ultrafast)$/.exec(id);
  return match ? { baseId: match[1]!, label: match[2] === "priority" ? "Fast" : "UltraFast" } : undefined;
}

export function unavailablePlanSpeed(models: ModelChoice[], id: string): string | undefined {
  const speed = savedPlanSpeed(id);
  if (!speed || baseModelForChoice(models, id)) return undefined;
  const label = models.find((model) => model.id === speed.baseId)?.label ?? speed.baseId.slice(8);
  return t("provider.unavailable", { label, speed: speed.label });
}

/** The engine a session runs on: what the live app says, otherwise what its model implies. */
export function engineOfSession(models: ModelChoice[], s: Pick<Session, "settings" | "engine">): Engine {
  if (s.engine) return runtimeEngine(s.engine);
  const m = findModel(models, s.settings.model);
  return m ? engineOfSource(m.source) : ownEngine();
}

/** A native session identifies its CLI even before discovery. A shared runtime never identifies its provider. */
export function sessionSourceLabel(session: Pick<Session, "engine" | "settings" | "fusion">, models: ModelChoice[], providers: ApiProvider[]): string {
  if (session.fusion) return "WittyFusion";
  const source = findModel(models, session.settings.model)?.source;
  if (source) return sourceLabel(source, providers);
  const engine = session.engine && runtimeEngine(session.engine);
  return engine && engine !== ownEngine() ? runtimeEngineLabel(engine) : t("source.unknown");
}

export function sourceLabel(source: string, providers: ApiProvider[] = []): string {
  if (sourceOf(source)?.billing !== "api") return engineLabel(source);
  return providers.find((p) => `api:${p.id}` === source)?.name.replace(/[（(].*$/, "") ?? engineLabel(source);
}

/** `OPENROUTER_API_KEY` out of `${OPENROUTER_API_KEY}`; null when it is not a well-formed reference. */
export function envNameOf(hint: string): string | null {
  const m = /^\$\{([A-Za-z_][A-Za-z0-9_]*)\}$/.exec(hint.trim());
  return m ? m[1]! : null;
}

/** Names in a stored reference list. Reject the entire list if any of its slots is invalid. */
export function envNamesOf(hint: string): string[] {
  const names = hint.split(",").map(envNameOf);
  return names.every((name): name is string => name !== null) ? names : [];
}

/** Show bare names for a stored comma-separated list. */
export function envVarText(hint: string): string {
  return hint.split(",").map((part) => part.trim().replace(/^\$\{/, "").replace(/\}$/, "")).join(", ");
}

/** Store bare names as `${NAME}` references. Pasted references are accepted too. */
export function envHintOf(typed: string): string {
  return typed.split(",").map((part) => {
    const name = envNameOf(part) ?? part.trim();
    return name ? `\${${name}}` : "";
  }).join(",");
}

/** A saved literal key can be reused only at the same interface and Base URL (see provider_secrets.endpoint). */
export function sameProviderEndpoint(a: Pick<ApiProvider, "kind" | "baseUrl">, b: Pick<ApiProvider, "kind" | "baseUrl">): boolean {
  const clean = (url: string) => url.trim().replace(/\/+$/, "");
  return a.kind === b.kind && clean(a.baseUrl) === clean(b.baseUrl);
}

/** The little tag on the model chip: where the model is billed. */
export function sourceTag(source: string): string {
  const billing = sourceOf(source)?.billing;
  return billing ? t(`source.billing.${billing}`) : t("source.unknown");
}
