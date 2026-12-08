// The standalone design review has no desktop preload. The live flag also exercises the missing-host screen.
const query = new URLSearchParams(window.location.search);

export const LIVE: boolean = !!window.wittycode || query.get("live") === "1";
if (window.wittycode) document.documentElement.dataset.host = "electron";

/** The theme and text size to start with in the live app, before Python has said which ones the user chose. Python can
 *  pass them in the page's URL (`?theme=dark&fs=md`) so that the first frame already has the right colours. */
export function liveSeed(): { theme: "system" | "light" | "dark"; fontScale: "sm" | "md" | "lg" } {
  const theme = query.get("theme");
  const fs = query.get("fs");
  return {
    theme: theme === "light" || theme === "dark" ? theme : "system",
    fontScale: fs === "sm" || fs === "lg" ? fs : "md",
  };
}
