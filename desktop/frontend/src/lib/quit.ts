import { t } from "./locale.ts";
/** What closing the window would cut short, said in the quit dialog. */
export interface QuitSession {
  mark?: string;
  /** messages waiting to be sent (they live in memory only) */
  queued?: unknown[];
  /** the goal (`/goal`) the conversation is working toward ("" or absent: none) */
  goal?: string;
}

/** The sentence of the quit dialog; "" when nothing would be lost (the window just closes). */
export function quitWarning(sessions: QuitSession[]): string {
  const working = sessions.filter((s) => s.mark === "running" || s.mark === "attention").length;
  const waiting = sessions.reduce((n, s) => n + (s.queued?.length ?? 0), 0);
  const goals = sessions.filter((s) => !!s.goal).length;
  if (working === 0 && waiting === 0 && goals === 0) return "";
  const lost = [waiting ? t("quit.waiting", { count: waiting }) : "", goals ? t("quit.goals", { count: goals }) : ""].filter(Boolean);
  const parts = [working ? t("quit.working", { count: working }) : "", lost.length ? t("quit.lost", { items: lost.join(t("common.comma")) }) : ""].filter(Boolean);
  return t("quit.restore", { details: parts.join(t("common.clause")) });
}
