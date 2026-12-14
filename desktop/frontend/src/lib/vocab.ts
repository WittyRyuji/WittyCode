// The words the page uses for settings values: reasoning levels, permission levels, modes, API formats and the provider
// presets. Shared by the design mock and the live app; the values are the ones Python uses.

import type { ApiKind, ApiProvider, Effort, Engine, ModelChoice } from "../../types";
import { runtimeSource } from "./sources.ts";
import { t } from "./locale.ts";

/** Every level an engine may name, with the wording of the menu. A model offers some of them. */
export const reasoningLevels = (): { value: Effort; label: string; hint: string }[] => [
  { value: "none", label: t("effort.none"), hint: t("effort.none_hint") },
  { value: "dynamic", label: t("effort.dynamic"), hint: t("effort.dynamic_hint") },
  { value: "off", label: "Off", hint: t("effort.off_hint") },
  { value: "minimal", label: "Minimal", hint: t("effort.minimal_hint") },
  { value: "low", label: "Low", hint: t("effort.low_hint") },
  { value: "medium", label: "Medium", hint: t("effort.medium_hint") },
  { value: "high", label: "High", hint: t("effort.high_hint") },
  { value: "xhigh", label: "XHigh", hint: t("effort.xhigh_hint") },
  { value: "max", label: "Max", hint: t("effort.max_hint") },
  { value: "ultra", label: "Ultra", hint: t("effort.ultra_hint") },
];

/** A level the menu has no wording for (an engine may add its own) keeps its name, with a capital like the others. */
const capitalised = (value: string) => value.charAt(0).toUpperCase() + value.slice(1);

/** The menu's word for a level. */
export const effortLabel = (value: string) => reasoningLevels().find((r) => r.value === value)?.label ?? capitalised(value);

/** The levels a model offers, in the model's own order (unknown model: all of them). */
export function reasoningChoices(model: ModelChoice | undefined): { value: string; label: string; hint?: string }[] {
  const levels = reasoningLevels();
  if (!model) return levels;
  return model.efforts.map((value) => levels.find((r) => r.value === value) ?? { value, label: capitalised(value) });
}

/** The registry supplies runtime scales and defaults; the catalogs supply their wording. */
export function permissionsFor(engine: Engine): { value: string; label: string; hint: string }[] {
  const source = runtimeSource(engine);
  const profile = source?.permissionProfile;
  return (source?.permissions ?? []).map((value) => ({
    value,
    label: t(`permission.${profile}.${value}.label`),
    hint: t(`permission.${profile}.${value}.hint`),
  }));
}
export const startingLevel = (engine: Engine) => runtimeSource(engine)?.defaultPermission ?? "";

export function fusionPreferenceText(value: number): string {
  const n = Math.max(0, Math.min(100, Math.round(value)));
  if (n === 0) return t("fusion.cost");
  if (n === 100) return t("fusion.quality");
  return t("fusion.balance", { value: n });
}

/** `spec` is the value the engines use for what the page calls Plan. */
export const modeChoices = () => [
  { value: "auto", label: "Auto", hint: t("mode.auto_hint") },
  { value: "spec", label: "Plan", hint: t("mode.spec_hint") },
];

/** The quick starts of the provider editor: format, address and what to ask for. */
export interface Preset {
  id: string;
  name: string;
  kind: ApiKind;
  baseUrl: string;
  keyMode: ApiProvider["keyMode"];
  envName?: string;
  /** the first model's id when the preset lists no `models` */
  example: string;
  local?: boolean;
  /** send the key as `Authorization: Bearer` (Anthropic format only) */
  bearer?: boolean;
  /** what the editor starts with, in place of `example` */
  models?: { id: string; displayName?: string; contextWindow?: number; images: boolean }[];
}

// The two Chinese services speak the Anthropic Messages format as well as OpenAI's; that one is chosen because both
// vendors' own Claude Code guides use it, and thinking blocks and tool calls travel in it the way the own loop sends them.
// MiMo's Token Plan keys (`tp-…`, team plans `ttp-…`) work only with the Token Plan's own addresses, one per region,
// and its guide sends the key as a bearer token.
const MIMO_MODELS: NonNullable<Preset["models"]> = [
  { id: "mimo-v2.6-pro", displayName: "MiMo V2.6 Pro", images: true },
  { id: "mimo-v2.6-flash", displayName: "MiMo V2.6 Flash", images: true },
];
const mimo = (id: string, region: string, host: string): Preset => ({
  id,
  name: t("preset.mimo", { region }),
  kind: "anthropic",
  baseUrl: `https://${host}.xiaomimimo.com/anthropic`,
  keyMode: "env",
  envName: "MIMO_API_KEY",
  example: "mimo-v2.6-pro",
  bearer: true,
  models: MIMO_MODELS,
});

export const providerPresets = (): Preset[] => [
  mimo("mimo-cn", t("preset.china"), "token-plan-cn"),
  mimo("mimo-sgp", t("preset.singapore"), "token-plan-sgp"),
  mimo("mimo-ams", t("preset.europe"), "token-plan-ams"),
  {
    id: "deepseek",
    name: "DeepSeek",
    kind: "anthropic",
    baseUrl: "https://api.deepseek.com/anthropic",
    keyMode: "env",
    envName: "DEEPSEEK_API_KEY",
    example: "deepseek-v4-pro",
    models: [
      // DeepSeek's own table: Pro does not read pictures, Flash does; both have a 1M window
      { id: "deepseek-v4-pro", displayName: "DeepSeek V4 Pro", contextWindow: 1_000_000, images: false },
      { id: "deepseek-flash", displayName: "DeepSeek Flash", contextWindow: 1_000_000, images: true },
    ],
  },
  { id: "openai", name: t("preset.openai"), kind: "openai", baseUrl: "https://api.openai.com/v1", keyMode: "env", envName: "OPENAI_API_KEY", example: "gpt-5.4" },
  { id: "anthropic", name: t("preset.anthropic"), kind: "anthropic", baseUrl: "https://api.anthropic.com", keyMode: "env", envName: "ANTHROPIC_API_KEY", example: "claude-sonnet-4-5-20250929" },
  { id: "openrouter", name: "OpenRouter", kind: "generic-chat-completion-api", baseUrl: "https://openrouter.ai/api/v1", keyMode: "env", envName: "OPENROUTER_API_KEY", example: "openai/gpt-oss-120b" },
  { id: "fireworks", name: "Fireworks AI", kind: "generic-chat-completion-api", baseUrl: "https://api.fireworks.ai/inference/v1", keyMode: "env", envName: "FIREWORKS_API_KEY", example: "accounts/fireworks/models/deepseek-v3p1-terminus" },
  { id: "groq", name: "Groq", kind: "generic-chat-completion-api", baseUrl: "https://api.groq.com/openai/v1", keyMode: "env", envName: "GROQ_API_KEY", example: "moonshotai/kimi-k2-instruct-0905" },
  { id: "gemini", name: "Google Gemini", kind: "generic-chat-completion-api", baseUrl: "https://generativelanguage.googleapis.com/v1beta/", keyMode: "env", envName: "GEMINI_API_KEY", example: "gemini-2.5-pro" },
  { id: "ollama", name: t("preset.ollama"), kind: "generic-chat-completion-api", baseUrl: "http://localhost:11434/v1", keyMode: "none", example: "qwen3:30b", local: true },
  { id: "lmstudio", name: t("preset.lmstudio"), kind: "generic-chat-completion-api", baseUrl: "http://localhost:1234/v1", keyMode: "none", example: t("preset.loaded"), local: true },
  { id: "bedrock", name: "AWS Bedrock", kind: "bedrock-converse", baseUrl: "", keyMode: "none", example: "anthropic.claude-sonnet-4-5-20250929-v1:0" },
  { id: "custom", name: t("preset.custom"), kind: "generic-chat-completion-api", baseUrl: "", keyMode: "env", example: "" },
];

export const apiFormats = (): Record<ApiKind, { label: string; hint: string }> => ({
  anthropic: { label: "Anthropic Messages", hint: t("preset.messages") },
  openai: { label: "OpenAI Responses", hint: t("preset.responses") },
  "generic-chat-completion-api": { label: "OpenAI Chat Completions", hint: t("preset.chat") },
  "bedrock-converse": { label: "AWS Bedrock Converse", hint: t("preset.bedrock") },
});

/** What the first message box and an empty conversation offer to start from. */
export const suggestions = () => [t("transcript.suggest_structure"), t("transcript.suggest_review"), t("transcript.suggest_tests")];
