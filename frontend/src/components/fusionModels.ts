import type { ModelChoice } from "../../../desktop/frontend/types";

/** Respect the same visibility setting as the conversation's model menu, including for ACP experts. */
export function fusionChoices(models: ModelChoice[], hidden: string[]): (ModelChoice & { labelSuffix?: string })[] {
  const omitted = new Set(hidden);
  return models.filter((model) => !omitted.has(model.id) && !!model.fusionBackend).flatMap((model) => [
    model,
    ...(model.source === "chatgpt" ? model.speedChoices ?? [] : [])
      .filter((speed) => !omitted.has(speed.modelId))
      .map((speed) => ({ ...model, id: speed.modelId, labelSuffix: speed.label })),
  ]);
}

/** Fusion's ACP adapter runs tools through the same permission bridge as the own model runner. */
export function fusionDisabledReason(model: ModelChoice, _main = false): string {
  return model.disabledReason ?? "";
}
