import { useEffect, useRef } from "react";
import type { DisplayMessage } from "../../types";
import { t } from "../lib/locale";
import { useStore } from "../store";

export function Message({ value, caption }: { value: DisplayMessage; caption?: string }) {
  if (typeof value === "string") return value;
  const code = `[${value.ErrorCode}]`;
  const text = caption?.includes(code) ? caption : `${code} ${caption ?? value.ErrorMsg}`;
  if (!value.ErrorDetail) return text;
  return <span className="message-with-detail">
    <span title={text}>{text}</span>
    <button type="button" className="linkbtn" aria-haspopup="dialog"
      onClick={() => useStore.setState({ errorDetails: value })}>{t("diagnostics.details")}</button>
  </span>;
}

/** A status notice can expire while the user is still reading its details. */
export function ErrorDetails() {
  const error = useStore((s) => s.errorDetails);
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    if (error) ref.current?.showModal();
  }, [error]);
  if (!error) return null;
  return <dialog ref={ref} className="dialog error-details" aria-labelledby="diagnostic-title"
    onKeyDown={(event) => event.stopPropagation()} onClose={() => useStore.setState({ errorDetails: null })}>
    <h2 id="diagnostic-title">{t("diagnostics.title")}</h2>
    <p className="selectable">[{error.ErrorCode}] {error.ErrorMsg}</p>
    <pre className="selectable">{error.ErrorDetail}</pre>
    <form method="dialog" className="dialog-btns">
      <button type="submit" className="btn primary">{t("diagnostics.close")}</button>
    </form>
  </dialog>;
}
