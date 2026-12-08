// Electron owns native geometry; the Python settings file is not rewritten by the host.
import { screen, type BrowserWindow, type Rectangle } from "electron";
import { readFileSync, renameSync, rmSync, writeFileSync } from "node:fs";

export const MIN_WIDTH = 900;
export const MIN_HEIGHT = 600;

type WindowProfile = { bounds: Rectangle; maximized: boolean };

function readProfile(file: string): WindowProfile | undefined {
  try {
    const data: unknown = JSON.parse(readFileSync(file, "utf8"));
    if (!data || typeof data !== "object" || !("bounds" in data) || !("maximized" in data)
        || typeof data.maximized !== "boolean" || !data.bounds || typeof data.bounds !== "object") return;
    const { x, y, width, height } = data.bounds as Rectangle;
    if (![x, y, width, height].every(value => Number.isSafeInteger(value) && Math.abs(value) < 1_000_000)
        || width < MIN_WIDTH || height < MIN_HEIGHT) return;
    const area = screen.getDisplayMatching({ x, y, width, height }).workArea;
    const w = Math.max(MIN_WIDTH, Math.min(width, area.width));
    const h = Math.max(MIN_HEIGHT, Math.min(height, area.height));
    return { bounds: {
      x: Math.max(area.x, Math.min(x, area.x + area.width - w)),
      y: Math.max(area.y, Math.min(y, area.y + area.height - h)), width: w, height: h,
    }, maximized: data.maximized };
  } catch {
    // A new or unreadable profile is not a startup error.
    return undefined;
  }
}

export function installWindowBounds(win: BrowserWindow, file: string): void {
  const saved = readProfile(file);
  if (saved) {
    win.setBounds(saved.bounds);
    if (saved.maximized) win.maximize();
  }
  win.on("close", event => {
    if (event.defaultPrevented) return;
    const temporary = `${file}.${process.pid}.tmp`;
    try {
      const value: WindowProfile = { bounds: win.getNormalBounds(), maximized: win.isMaximized() };
      writeFileSync(temporary, JSON.stringify(value), { flag: "wx" });
      try { renameSync(temporary, file); }
      finally { rmSync(temporary, { force: true }); }
    } catch {
      // Never keep a window open just because its position could not be saved.
    }
  });
}
