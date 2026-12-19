import { t } from "./locale.ts";
import { API_EFFORTS } from "./providerDefaults.ts";

export function reasoningArgsProblem(text: string | undefined): string {
  if (!text?.trim()) return "";
  let value: unknown;
  try { value = JSON.parse(text); } catch { return t("provider.effort_invalid"); }
  if (typeof value !== "object" || value === null || Array.isArray(value)) return t("provider.effort_object");
  for (const [effort, fragment] of Object.entries(value)) {
    if (!API_EFFORTS.some((level) => level === effort) || typeof fragment !== "object" || fragment === null || Array.isArray(fragment)) {
      return t("provider.effort_levels");
    }
  }
  const finite = (v: unknown): boolean => typeof v === "number" ? Number.isFinite(v) : v !== null && typeof v === "object" ? Object.values(v).every(finite) : true;
  if (!finite(value)) return t("provider.effort_finite");
  return "";
}

export function hasAdvancedProviderOptions(provider: { headers: unknown[]; extraArgs: string; reasoningArgs?: string; reasoningArgsMixed?: boolean } | undefined): boolean {
  return !!provider && (provider.headers.length > 0 || !!provider.extraArgs || !!provider.reasoningArgs || !!provider.reasoningArgsMixed);
}
