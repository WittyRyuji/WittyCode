// Test-only Chromium surface for renderer checks; not included in the packaged desktop host.
import { app, BrowserWindow } from "electron";
import { existsSync } from "node:fs";
import { resolve } from "node:path";
import { parseArgs } from "node:util";

async function run(): Promise<void> {
  const { values } = parseArgs({
    args: process.argv.slice(2),
    options: { profile: { type: "string" }, width: { type: "string" }, height: { type: "string" },
      port: { type: "string" }, "hide-scrollbars": { type: "boolean" } },
  });
  const width = Number(values.width), height = Number(values.height), port = Number(values.port);
  if (!values.profile || !existsSync(values.profile) || ![width, height, port].every(Number.isSafeInteger)
      || width < 240 || height < 200 || port < 1024 || port > 65535) throw new Error("Invalid renderer fixture options");
  const path = resolve(values.profile);
  app.setPath("userData", path);
  app.setPath("sessionData", path);
  app.commandLine.appendSwitch("remote-debugging-address", "127.0.0.1");
  app.commandLine.appendSwitch("remote-debugging-port", String(port));
  app.commandLine.appendSwitch("disable-background-networking");
  app.commandLine.appendSwitch("disable-backgrounding-occluded-windows");
  // The fixtures assert CSS geometry; do not inherit the monitor's fractional Windows DPI.
  app.commandLine.appendSwitch("force-device-scale-factor", "1");
  if (values["hide-scrollbars"]) app.commandLine.appendSwitch("hide-scrollbars");
  await app.whenReady();
  const window = new BrowserWindow({ width, height, useContentSize: true, show: false,
    webPreferences: { sandbox: true, contextIsolation: true, nodeIntegration: false, backgroundThrottling: false } });
  window.webContents.session.setPermissionRequestHandler((_page, _permission, respond) => respond(false));
  window.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  app.on("window-all-closed", () => app.quit());
  await window.loadURL("about:blank");
  // Chromium does not advance compositor animations in a never-shown Windows window.
  window.showInactive();
}

void run().catch((error: unknown) => {
  console.error(error instanceof Error ? error.message : "Renderer fixture failed");
  app.exit(1);
});
