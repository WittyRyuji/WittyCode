// Window boundary for the Electron host. The composition root supplies the child and the installed page,
// not values received from the renderer. A preview must never inherit this window's preload or IPC handlers.
import { app, BrowserWindow, protocol, session } from "electron";
import { execFileSync, spawn } from "node:child_process";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { commands } from "./commands";
import { nativeActions } from "./nativeActions";
import { ServiceClient, type ServicePipe } from "./serviceClient";
import { installVideoProtocol } from "./videoProtocol";
import { installWebPreview, pageScheme } from "./webPreview";
import { installWindowBounds, MIN_HEIGHT, MIN_WIDTH } from "./windowBounds";

protocol.registerSchemesAsPrivileged([
  { scheme: "witty-media", privileges: { standard: true, secure: true, corsEnabled: true, stream: true } },
  { scheme: pageScheme, privileges: { standard: true, secure: true, corsEnabled: true, supportFetchAPI: true } },
]);

// Resolve the checked-in desktop icon from the compiled host, not from the page or working directory.
const WINDOW_ICON = app.isPackaged ? resolve(process.resourcesPath, "../WittyCode.ico")
  : resolve(__dirname, "../../asset/icon.ico");

function createWindow(preload?: string, trustedPage?: string): BrowserWindow {
  const profile = session.fromPartition(preload ? "wittycode-desktop" : "wittycode-preview");
  const win = new BrowserWindow({
    title: preload ? "WittyCode" : "WittyCode · 设计预览", width: 1320, height: 860, show: false,
    icon: WINDOW_ICON,
    frame: !preload,
    ...(preload && { minWidth: MIN_WIDTH, minHeight: MIN_HEIGHT }),
    webPreferences: { preload, session: profile, sandbox: true, contextIsolation: true,
      nodeIntegration: false, webviewTag: !!trustedPage, webSecurity: true,
      additionalArguments: preload ? [`--wittycode-commands=${Object.keys(commands).join(",")}`, `--wittycode-build-id=${getBuildId()}`] : [],
      autoplayPolicy: preload ? "no-user-gesture-required" : "user-gesture-required" },
  });
  // Chromium requests permission at write time, separately from checking permission state.
  const allowWrite = (wc: Electron.WebContents | null, permission: string,
    details: { isMainFrame: boolean; requestingUrl?: string }) =>
    permission === "clipboard-sanitized-write" && wc === win.webContents && details.isMainFrame &&
    !!trustedPage && details.requestingUrl === trustedPage;
  profile.setPermissionCheckHandler((wc, permission, _origin, details) => allowWrite(wc, permission, details));
  profile.setPermissionRequestHandler((wc, permission, done, details) => done(allowWrite(wc, permission, details)));
  win.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  win.webContents.on("will-navigate", event => event.preventDefault());
  if (!trustedPage) win.webContents.on("will-attach-webview", event => event.preventDefault());
  win.once("ready-to-show", () => win.show());
  return win;
}

export function previewWindow(pageFile: string) {
  const win = createWindow();
  return { win, loaded: win.loadFile(pageFile) };
}

type ServiceProcess = ServicePipe & {
  pid?: number; exitCode: number | null; signalCode: NodeJS.Signals | null; kill(): boolean;
};

export function desktopWindow(pageFile: string, preload: string, child: ServiceProcess, boundsFile?: string) {
  // The production window stays a live page even if its preload fails. Only previewWindow opens the demo.
  const page = `${pathToFileURL(pageFile).href}?live=1`;
  const win = createWindow(preload, page);
  const contents = win.webContents;
  const publish = (name: string, payload: unknown) => {
    if (!contents.isDestroyed() && contents.getURL() === page) contents.send("witty:event", name, payload);
  };
  const service = new ServiceClient(child, publish, text => publish("host.disconnected", { text }), nativeActions(win, publish));
  const removeVideo = installVideoProtocol(contents.session, service);
  const grantHtml = installWebPreview(contents, page);
  let closed = false;
  let closeRequested = false;
  let rendererConnected = false;
  contents.on("did-start-navigation", ({ isMainFrame, isSameDocument }) => {
    if (isMainFrame && !isSameDocument) rendererConnected = false;
  });
  const windowCommand = (name: string): unknown => {
    if (name === "window.close") {
      closeRequested = true;
      setImmediate(() => { if (!win.isDestroyed()) win.close(); });
    } else if (name === "window.minimize") win.minimize();
    else if (name === "window.toggleMaximize") {
      if (win.isMaximized()) win.unmaximize();
      else win.maximize();
      return win.isMaximized();
    } else if (name === "window.isMaximized") return win.isMaximized();
    return null; // Electron implements drag and resize natively.
  };
  for (const [name, valid] of Object.entries(commands)) {
    contents.ipc.handle(`witty:${name}`, async (event, params) => {
      if (event.sender !== contents || !event.senderFrame || event.senderFrame !== contents.mainFrame ||
          event.senderFrame.url !== page || !valid(params)) return { ok: false, error: "桌面命令来源或参数无效。" };
      try {
        // app.init is sent after the live page has subscribed to its closeRequested event.
        if (name === "app.init") rendererConnected = true;
        const value = name.startsWith("window.") ? windowCommand(name) : await service.call(name, params);
        if (name === "files.read" && value && typeof value === "object" && "kind" in value && value.kind === "html" && "path" in value && typeof value.path === "string") {
          return { ok: true, value: { ...value, previewUrl: await grantHtml(value.path) } };
        }
        if (name === "app.init" && value && typeof value === "object") {
          return { ok: true, value: { ...value, maximized: win.isMaximized() } };
        }
        return { ok: true, value };
      } catch (error) {
        return { ok: false, error: error instanceof Error ? error.message : "桌面操作失败。" };
      }
    });
  }
  win.on("close", (event) => {
    if (!closeRequested && rendererConnected && !contents.isDestroyed() && contents.getURL() === page) {
      event.preventDefault();
      publish("closeRequested", {});
    }
  });
  if (boundsFile) installWindowBounds(win, boundsFile);
  const windowState = () => publish("window", { maximized: win.isMaximized() });
  win.on("maximize", windowState);
  win.on("unmaximize", windowState);
  const ended = new Promise<void>(resolve => child.once("close", () => { closed = true; resolve(); }));
  const finished = new Promise<void>(resolve => win.once("closed", () => {
    removeVideo();
    service.close();
    const timer = closed ? undefined : setTimeout(() => {
      if (child.pid && child.exitCode === null && child.signalCode === null && process.platform === "win32") {
        const kill = spawn("taskkill.exe", ["/PID", String(child.pid), "/T", "/F"], { stdio: "ignore", windowsHide: true });
        kill.once("error", () => child.kill());
        kill.once("exit", (code) => { if (code !== 0) child.kill(); });
      } else if (!closed) child.kill();
    }, 3500);
    void ended.then(() => { clearTimeout(timer); resolve(); });
  }));
  const loaded = win.loadURL(page).catch(error => {
    if (!win.isDestroyed()) win.destroy();
    throw error;
  });
  return { win, loaded, finished };
}

function getBuildId(): string {
  if (app.isPackaged) return "";
  // Resolve Git metadata from the host checkout, never from the user's open project.
  const rev = (flag: string) => execFileSync("git", ["rev-parse", flag, "HEAD"], {
    cwd: __dirname, encoding: "utf8", stdio: ["ignore", "pipe", "ignore"], timeout: 1000, windowsHide: true,
  }).trim();
  try {
    return `${rev("--abbrev-ref")} · ${rev("--short")}`;
  } catch {
    return ""; // Source archives and installations without Git still open normally.
  }
}
