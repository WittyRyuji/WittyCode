import { t } from "../lib/locale";
import { useStore } from "../store";
import type { SoundKey, SoundKind } from "../../protocol";
import { Field, Switch } from "./formkit";

export function SoundSettings() {
  const sounds: { kind: SoundKind; key: SoundKey; label: string; hint: string }[] = [
    { kind: "question", key: "soundQuestion", label: t("sound.question"), hint: t("sound.question_hint") },
    { kind: "complete", key: "soundComplete", label: t("sound.done"), hint: t("sound.done_hint") },
    { kind: "error", key: "soundError", label: t("sound.error"), hint: t("sound.error_hint") },
  ];
  const s = useStore();
  return (
    <section className="sound-settings" aria-label={t("sound.settings")}>
      <Field label={t("sound.title")} hint={t("sound.hint")}>
        <Switch on={s.soundEnabled} onChange={s.setSoundEnabled} label={t("sound.enabled")} />
      </Field>
      {sounds.map(({ kind, key, label, hint }) => (
        <div className="sound-setting" key={kind}>
          <div className="sound-heading"><label className="field-label" htmlFor={`sound-${kind}`}>{label}</label><span className="field-hint">{hint}</span></div>
          <div className="sound-path-row">
            <input id={`sound-${kind}`} className="textin selectable" aria-label={t("sound.path", { label })} title={s[key]} value={s[key]} readOnly />
            <button type="button" className="btn small" onClick={() => s.pickSound(kind)} aria-label={t("sound.pick", { label })}>{t("sound.choose")}</button>
            <button type="button" className="btn small" onClick={() => s.setSoundPath(key, "")} aria-label={t("sound.restore", { label })}>{t("common.default")}</button>
            <button type="button" className="btn small" disabled={!s.soundEnabled} onClick={() => s.previewSound(kind)} aria-label={t("sound.play", { label })}>{t("sound.preview")}</button>
          </div>
        </div>
      ))}
    </section>
  );
}
