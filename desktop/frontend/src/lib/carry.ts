import { t } from "./locale.ts";
import type { CarryItem, HandoffChoice } from "../../protocol";

// Type imports only: check/unit.mjs runs this file in plain Node, which cannot resolve extensionless imports.

const MIB = 1024 * 1024;
/** Past this a pick is refused, not asked about (core/attachments.HARD_*): the page only has it for older Pythons. */
const HARD_DEFAULT = { files: 50, bytes: 200 * MIB };

/** What an attachment is called in the list, and how it will travel when ticked. */
export const carryKind = (kind: CarryItem["kind"]) => kind === "pdf" ? "PDF" : t(kind === "text" ? "carry.text" : "carry.image");
const HOW_KEYS: Record<Exclude<CarryItem["as"], "">, string> = {
  text: "carry.as_text",
  image: "carry.as_image",
  pdf: "carry.as_pdf",
};
export const carryHow = (as: keyof typeof HOW_KEYS) => t(HOW_KEYS[as]);

/** The size as Python words it (core/attachments.format_size), so the page and Python say the same sentence. */
const size = (n: number): string => (n < 1024 ? `${n} B` : n < MIB ? `${(n / 1024).toFixed(1)} KB` : `${(n / MIB).toFixed(1)} MB`);

export interface CarryOverage {
  /** "": the first message holds no more than a message usually does. Else by how much it is over (core/attachments.Overage.describe). */
  over: string;
  /** "": fine. Else why this much cannot go at all (past the safety ceiling), and the pick is not offered. */
  blocked: string;
}

/** Pictures and PDF files travel as files, with the next message; one message usually holds 10 of them and 20 MB. More is
 *  the user's call: the page says by how much (`over`) and the user confirms, nothing is refused or dropped for it. What
 *  the message box already holds goes with that message too and counts. Only past the safety ceiling (`hard`) is it
 *  `blocked`. The same rule, and the same words, as core/handoff.carry_overage. */
export function carryOverage(choice: HandoffChoice, picked: readonly string[]): CarryOverage {
  const chosen = new Set(picked);
  const files = choice.attachments.filter((a) => chosen.has(a.id) && (a.as === "image" || a.as === "pdf"));
  if (files.length === 0) return { over: "", blocked: "" }; // nothing of this pick travels as a file: the send's own matter
  const inBox = choice.drafts ?? { count: 0, bytes: 0 };
  const count = files.length + inBox.count;
  const total = files.reduce((sum, a) => sum + a.bytes, 0) + inBox.bytes;
  const hard = choice.hard ?? HARD_DEFAULT;
  if (count > hard.files || total > hard.bytes) {
    return {
      over: "",
      blocked: t("carry.maximum", { limit: hard.files, mb: Math.floor(hard.bytes / MIB), count, size: size(total) }),
    };
  }
  const parts: string[] = [];
  if (count > choice.limits.files) parts.push(t("carry.extra_files", { count: count - choice.limits.files }));
  if (total > choice.limits.bytes) parts.push(t("carry.extra_size", { size: size(total - choice.limits.bytes) }));
  if (parts.length === 0) return { over: "", blocked: "" };
  return {
    over: t("carry.over", { excess: parts.join(t("common.list_separator")), count, size: size(total), limit: choice.limits.files, mb: Math.floor(choice.limits.bytes / MIB) }),
    blocked: "",
  };
}
