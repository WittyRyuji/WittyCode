import { t } from "./locale.ts";
// The ChatGPT Plan engine's words on the page. OpenAI's UI guidelines for apps that use a ChatGPT plan ask for these: the
// sign-in button says "Continue with ChatGPT", an app that is using the plan says "Using ChatGPT plan" near the composer
// or the model selector with a "Manage usage" link to the user's ChatGPT usage settings (the page writes the plan with a
// capital P, as the user asked).

import type { ChatGPTAccount, LimitWindow } from "../../types";

/** Where the user sees what apps used of the plan and sets each app's limit. */
export const CHATGPT_USAGE_URL = "https://chatgpt.com/settings/usage";

export type Tone = "ok" | "warn" | "off" | "busy";

/** The state line of the account card, and its tone. */
export function chatgptState(a: ChatGPTAccount): { text: string; tone: Tone } {
  if (!a.available) return { text: t("account.unavailable"), tone: "off" };
  if (a.auth === "signing-in") return { text: t("account.wait"), tone: "busy" };
  if (a.auth === "signed-in") {
    if (!a.planEnabled) return { text: t("account.no_plan", { account: a.email || "ChatGPT" }), tone: "warn" };
    return { text: [t("account.signed_in"), a.email, t("account.use_plan")].filter(Boolean).join(" · "), tone: "ok" };
  }
  return { text: t("account.signed_out"), tone: "off" };
}

/** The account a conversation is paid by is usable: signed in and the plan allowed. */
export const chatgptReady = (a: ChatGPTAccount) => a.available && a.auth === "signed-in" && a.planEnabled;

/** How much of the plan is used. OpenAI gives an app signed in this way no way to read it (the usage endpoint refuses its
 *  token and the responses carry no limit headers), and WittyCode reads no other program's login to find out: the figures
 *  are unknown, and the reason is said; "Manage usage" opens the user's ChatGPT usage page. */
export type PlanUsage = { known: true; percent: number; plan: string; windows: LimitWindow[] } | { known: false; why: string };

export function planUsage(chatgpt: ChatGPTAccount): PlanUsage {
  if (!chatgptReady(chatgpt)) return { known: false, why: t("account.no_login") };
  return { known: false, why: t("account.no_usage") };
}

/** The ring's colour class: the same thresholds as the Limit figures of the status bar. */
export const usageLevel = (percent: number) => (percent >= 95 ? "crit" : percent >= 80 ? "warn" : "");
