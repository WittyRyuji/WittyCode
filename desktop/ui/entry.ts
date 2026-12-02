// The packaged host discovers only its bundled Python service and page.
import { app } from "electron";
import { spawn } from "node:child_process";
import { mkdirSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { parseArgs } from "node:util";
import { desktopWindow, previewWindow } from "./main";

async function run(): Promise<void> {
  const { values } = parseArgs({
    args: process.argv.slice(process.defaultApp ? 2 : 1),
    options: {
      page: { type: "string" }, profile: { type: "string" }, preview: { type: "boolean" },
      python: { type: "string" }, settings: { type: "string" }, project: { type: "string", multiple: true },
      "remote-debugging-port": { type: "string" },
    },
  });
  const install = resolve(process.resourcesPath, "..");
  const settings = values.settings ?? (app.isPackaged
    ? resolve(process.env.WITTYCODE_SETTINGS ?? resolve(app.getPath("appData"), "WittyCode", "settings.json"))
    : undefined);
  const python = values.python ?? (app.isPackaged ? resolve(install, "python", "python.exe") : undefined);
  const pageFile = values.page ?? (app.isPackaged
    ? resolve(install, "app", "desktop", "ui_dist", "index.html") : undefined);
  if (!pageFile || (!values.preview && (!python || !settings))) throw new Error("Missing desktop runtime paths");
  const profile = resolve(values.profile ?? resolve(dirname(settings ?? pageFile), "electron"));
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
  const child = spawn(resolve(python!), [
    "-B", "-m", "desktop.ui.service_entry", "--settings", resolve(settings!), ...projects,
  ], { stdio: "pipe", windowsHide: true });
  const { loaded, finished } = desktopWindow(page, resolve(__dirname, "preload.js"), child);
  void finished.then(() => app.quit());
  await loaded;
}

void run().catch(() => {
  console.error("WittyCode could not start. Check the supplied build, profile, and Python executable.");
  app.exit(1);
});
