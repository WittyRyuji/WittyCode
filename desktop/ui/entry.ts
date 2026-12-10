// The packaged host discovers only its bundled Python service and page.
import { app } from "electron";
import { spawn } from "node:child_process";
import { mkdirSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { parseArgs } from "node:util";
import { desktopWindow, previewWindow } from "./main";
import { writeHostError, type HostErrorReason } from "./host/errorLog";

let errorLog: ((reason: HostErrorReason) => Promise<void>) | undefined;

async function report(reason: HostErrorReason): Promise<void> {
  try { await errorLog?.(reason); }
  catch { console.error("WittyCode could not write its host error log."); }
}

async function run(): Promise<void> {
  const { values } = parseArgs({
    args: process.argv.slice(process.defaultApp ? 2 : 1),
    options: {
      page: { type: "string" }, profile: { type: "string" }, preview: { type: "boolean" },
      python: { type: "string" }, settings: { type: "string" }, project: { type: "string", multiple: true },
      "service-debug": { type: "boolean" }, "user-data-dir": { type: "string" },
      "remote-debugging-port": { type: "string" },
    },
  });
  const install = resolve(process.resourcesPath, "..");
  const override = values.settings ?? (process.env.WITTYCODE_SETTINGS?.trim() || undefined);
  const settings = resolve(override ?? resolve(process.env.APPDATA?.trim() || app.getPath("appData"),
    "WittyCode", "settings.json"));
  const python = values.python ?? (app.isPackaged ? resolve(install, "python", "python.exe") : undefined);
  if (python) errorLog = reason => writeHostError(resolve(python), settings, reason);
  const pageFile = values.page ?? (app.isPackaged
    ? resolve(install, "app", "desktop", "ui_dist", "index.html") : undefined);
  if (!pageFile || (!values.preview && !python)) throw new Error("Missing desktop runtime paths");
  const profile = resolve(values.profile ?? resolve(dirname(settings), "electron"));
  mkdirSync(profile, { recursive: true });
  app.setPath("userData", profile);
  app.setPath("sessionData", profile);
  app.on("window-all-closed", () => {}); // Close the Python service before exiting the main process.
  await app.whenReady();
  const page = resolve(pageFile);
  if (values.preview) {
    const { win, loaded } = previewWindow(page);
    win.once("closed", () => app.quit());
    await loaded;
    return;
  }
  const projects = (values.project ?? []).flatMap(path => ["--project", resolve(path)]);
  // Let Python apply its copy-only legacy settings migration only for the implicit default.
  const settingsArg = override === undefined ? [] : ["--settings", settings];
  const child = spawn(resolve(python!), [
    "-B", "-m", "desktop.ui.service_entry", ...settingsArg, ...projects, ...(values["service-debug"] ? ["--debug"] : []),
  ], { stdio: "pipe", windowsHide: true });
  if (values["service-debug"]) child.stderr.pipe(process.stderr);
  const { loaded, finished } = desktopWindow(page, resolve(__dirname, "preload.js"), child,
    resolve(profile, "window.json"), () => { void report("app.host.disconnected"); });
  void finished.then(() => app.quit());
  await loaded;
}

void run().catch(async () => {
  await report("app.host.start_failed");
  console.error("WittyCode could not start. Check the supplied build, profile, and Python executable.");
  app.exit(1);
});
