// Host-only system actions. Paths here come from Python, not a generic renderer endpoint.
import { BrowserWindow, dialog, shell } from "electron";
import { spawn } from "node:child_process";
import { open } from "node:fs/promises";
import { basename, extname, isAbsolute } from "node:path";

const MAX_SOUND = 10 * 1024 * 1024; // Match the existing Python sound admission limit.
const SOUND_TYPES = new Map([[".wav", "audio/wav"], [".mp3", "audio/mpeg"]]);

function argument(params: unknown, key: string): string {
  if (!params || typeof params !== "object" || !Object.hasOwn(params, key)) throw new Error("Missing host argument");
  const value = (params as Record<string, unknown>)[key];
  if (typeof value !== "string" || value.includes("\0")) throw new Error("Invalid host argument");
  return value;
}

function pathArgument(params: unknown): string {
  const path = argument(params, "path");
  if (!isAbsolute(path)) throw new Error("Expected an absolute path");
  return path;
}

async function audioSource(path: string): Promise<string> {
  const type = SOUND_TYPES.get(extname(path).toLowerCase());
  if (!type) throw new Error("Invalid sound type");
  const file = await open(path, "r");
  try {
    const stat = await file.stat();
    if (!stat.isFile() || stat.size <= 0 || stat.size > MAX_SOUND) throw new Error("Invalid sound size");
    const buffer = Buffer.allocUnsafe(stat.size);
    const { bytesRead } = await file.read(buffer, 0, buffer.length, 0);
    if (bytesRead !== buffer.length) throw new Error("Sound was truncated");
    return `data:${type};base64,${buffer.toString("base64")}`;
  } finally {
    await file.close();
  }
}

export function nativeActions(win: BrowserWindow, publish: (name: string, payload: unknown) => void) {
  let sound = 0;
  return async (method: string, params: unknown): Promise<unknown> => {
    if (win.isDestroyed()) throw new Error("Desktop window closed");
    if (method === "dialog.folder" || method === "dialog.files" || method === "dialog.sound") {
      const options: Electron.OpenDialogOptions = { defaultPath: argument(params, "start"), properties: [] };
      if (method === "dialog.folder") options.properties = ["openDirectory"];
      else if (method === "dialog.files") options.properties = ["openFile", "multiSelections"];
      else {
        options.properties = ["openFile"];
        options.filters = [{ name: argument(params, "label"), extensions: ["wav", "mp3"] }];
      }
      const selected = await dialog.showOpenDialog(win, options);
      return selected.canceled ? [] : selected.filePaths;
    }
    if (method === "audio.stop") {
      sound++;
      publish("host.audio", { src: null });
      return;
    }
    if (method === "audio.play") {
      const sequence = ++sound;
      const src = await audioSource(pathArgument(params));
      if (sequence === sound) publish("host.audio", { src });
      return;
    }
    if (method === "shell.openExternal") {
      const url = new URL(argument(params, "url"));
      if (!["http:", "https:", "mailto:"].includes(url.protocol)) throw new Error("Invalid URL scheme");
      return shell.openExternal(url.href);
    }
    if (method === "shell.openPath") {
      const path = pathArgument(params);
      if (await shell.openPath(path)) throw new Error(`Cannot open ${basename(path)}`);
      return;
    }
    if (method === "shell.reveal") return shell.showItemInFolder(pathArgument(params));
    if (method === "shell.openWith" && process.platform === "win32") {
      const path = pathArgument(params);
      const child = spawn("rundll32.exe", ["shell32.dll,OpenAs_RunDLL", path], { windowsHide: true, stdio: "ignore" });
      await new Promise<void>((resolve, reject) => { child.once("spawn", resolve); child.once("error", reject); });
      child.unref(); // the user, not the application, owns the OS chooser after it opens
      return;
    }
    throw new Error("Unsupported desktop action");
  };
}
