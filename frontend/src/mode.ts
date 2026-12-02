// The live desktop has a host bridge; the standalone design review uses mock data. `?live=1` is for the existing
// live checks, which supply a fake transport in a plain browser.

declare global {
  interface Window {
    qt?: { webChannelTransport?: unknown };
  }
}

const query = new URLSearchParams(window.location.search);

export const LIVE: boolean = !!(window.wittycode || window.qt?.webChannelTransport) || query.get("live") === "1";
if (window.wittycode) document.documentElement.dataset.host = "electron";

/** The outline of the window, which only Python knows (`?frame=round|square`, see `desktop/ui/winframe.py`): the Qt
 *  window has no frame, so the page draws a thin line along its edge, with the corners Windows gives the window (round
 *  on Windows 11). Null: no outline (the design review, a plain browser, a platform without the system's shadow). */
export const FRAME: "round" | "square" | null = ((f) => (f === "round" || f === "square" ? f : null))(query.get("frame"));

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
