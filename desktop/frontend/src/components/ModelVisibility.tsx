import { t } from "../lib/locale";
import { useState } from "react";
import { ChevronRight } from "lucide-react";
import { useStore } from "../store";
import type { ModelChoice } from "../../types";
import { Switch } from "./formkit";

/** The models of one maker under that maker's name (like the model menu); sources without makers have no headings. */
function byMaker(models: ModelChoice[]): [string | null, ModelChoice[]][] {
  if (!models.some((m) => m.group)) return [[null, models]];
  const groups = new Map<string, ModelChoice[]>();
  for (const m of models) groups.set(m.group ?? t("visibility.other"), [...(groups.get(m.group ?? t("visibility.other")) ?? []), m]);
  return [...groups];
}

/** Which of one source's models the conversation's model menu offers: a switch for each, and show / hide all. Folded
 *  away by default (a provider may list a few dozen). Renders nothing while the source has no models to choose from. */
export function ModelVisibility({ source }: { source: string }) {
  const models = useStore((s) => s.models);
  const hidden = useStore((s) => s.hiddenModels);
  const setVisible = useStore((s) => s.setModelsVisible);
  const [open, setOpen] = useState(false);
  const own = models.filter((m) => m.source === source && !m.disabled);
  if (own.length === 0) return null;
  const ids = own.map((m) => m.id);
  const shown = own.filter((m) => !hidden.includes(m.id)).length;
  return (
    <div className="mvis" data-source={source}>
      <button type="button" className="disclose" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
        <ChevronRight size={14} className={open ? "down" : ""} /> {t("visibility.title")}
        <span className="mvis-count num">
          {shown} / {own.length}
        </span>
      </button>
      {open && (
        <div className="mvis-body">
          <p className="mvis-hint">{t("visibility.hint")}</p>
          <div className="mvis-bulk">
            <button type="button" className="btn small" disabled={shown === own.length} onClick={() => setVisible(ids, true)}>
              {t("visibility.show_all")}
            </button>
            <button type="button" className="btn small" disabled={shown === 0} onClick={() => setVisible(ids, false)}>
              {t("visibility.hide_all")}
            </button>
          </div>
          {byMaker(own).map(([maker, list]) => (
            <div key={maker ?? "all"} className="mvis-group">
              {maker && <div className="mvis-maker">{maker}</div>}
              {list.map((m) => (
                <div key={m.id} className="mvis-row">
                  <div className="mvis-name">
                    <span>{m.label}</span>
                    {m.note && <span className="mvis-note">{m.note}</span>}
                  </div>
                  <Switch on={!hidden.includes(m.id)} onChange={(v) => setVisible([m.id], v)} label={t("visibility.show", { name: m.label })} />
                </div>
              ))}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
