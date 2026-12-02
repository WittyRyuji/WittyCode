// S1 source entry point. Python executable, page and profile are explicit until packaging supplies them.
import { app } from "electron";
import { spawn } from "node:child_process";
import { mkdirSync } from "node:fs";
import { resolve } from "node:path";
import { parseArgs } from "node:util";
import { desktopWindow, previewWindow } from "./main";

async function run(): Promise<void> {
  const { values } = parseArgs({
    args: process.argv.slice(2),
    options: {
      page: { type: "string" }, profile: { type: "string" }, preview: { type: "boolean" },
      python: { type: "string" }, settings: { type: "string" }, project: { type: "string", multiple: true },
    },
  });
  if (!values.page || !values.profile) throw new Error("--page and --profile are required");
  if (!values.preview && (!values.python || !values.settings)) throw new Error("--python and --settings are required");
  const profile = resolve(values.profile);
  mkdirSync(profile, { recursive: true });
  app.setPath("userData", profile);
  app.setPath("sessionData", profile);
  app.on("window-all-closed", () => {}); // Close the Python service before exiting the main process.
  await app.whenReady();
  const page = resolve(values.page);
  if (values.preview) {
    const { win, loaded } = previewWindow(page);
    win.once("closed", () => app.quit());
    await loaded;
    return;
  }
  const projects = (values.project ?? []).flatMap(path => ["--project", resolve(path)]);
  const child = spawn(resolve(values.python!), [
    "-B", "-m", "desktop.ui.service_entry", "--settings", resolve(values.settings!), ...projects,
  ], { stdio: "pipe", windowsHide: true });
  const { loaded, finished } = desktopWindow(page, resolve(__dirname, "preload.js"), child);
  void finished.then(() => app.quit());
  await loaded;
}

void run().catch(() => {
  console.error("WittyCode could not start. Check the supplied build, profile, and Python executable.");
  app.exit(1);
});
