import type { ModelChoice, SessionSettings } from "../../../desktop/frontend/types";
import { baseModelForChoice, engineOfSource, findModel } from "./models";
import { permissionsFor, startingLevel } from "./vocab";


/** The settings a session (or the defaults) end up with when the model changes: whatever the new model and its engine
 *  do not know is replaced by that model's own starting value. `changed` names what had to be replaced. */
export function settingsForModel(models: ModelChoice[], base: SessionSettings, modelId: string): { settings: SessionSettings; changed: ("reasoning" | "autonomy")[] } {
  const m = findModel(models, modelId);
  const settings = { ...base, model: modelId };
  const changed: ("reasoning" | "autonomy")[] = [];
  if (!m || (base.model !== modelId && baseModelForChoice(models, base.model) === baseModelForChoice(models, modelId))) {
    return { settings, changed }; // Changing only the speed keeps the current reasoning and permissions.
  }
  if (m.efforts.length === 0 ? settings.reasoning !== "" : !m.efforts.includes(settings.reasoning)) {
    settings.reasoning = m.defaultEffort;
    changed.push("reasoning");
  }
  const engine = engineOfSource(m.source);
  if (!permissionsFor(engine).some((l) => l.value === settings.autonomy)) {
    settings.autonomy = startingLevel(engine);
    changed.push("autonomy");
  }
  return { settings, changed };
}
