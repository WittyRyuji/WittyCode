// Untrusted documents never navigate the app page or share its session or preload.
import { net, session, type WebContents } from "electron";
import { randomUUID } from "node:crypto";
import { lstat, realpath } from "node:fs/promises";
import { basename, dirname, relative, resolve } from "node:path";
import { pathToFileURL } from "node:url";

export const pageScheme = "witty-page";
const localPartition = "wittycode-html", webPartition = "wittycode-web";
const asset = /\.(?:html?|css|m?js|json|png|jpe?g|gif|svg|ico|webp|avif|woff2?|ttf|wasm|mp[34]|webm)$/i;

export function installWebPreview(contents: WebContents, trustedPage: string) {
  const local = session.fromPartition(localPartition), web = session.fromPartition(webPartition);
  const folders = new Map<string, string>();
  const localUrl = (url: string) => URL.canParse(url) && new URL(url).protocol === `${pageScheme}:` && folders.has(new URL(url).hostname);
  const remoteUrl = (url: string) => /^https?:\/\//i.test(url);
  for (const profile of [local, web]) {
    profile.setPermissionCheckHandler(() => false);
    profile.setPermissionRequestHandler((_wc, _perm, done) => done(false));
    profile.setDevicePermissionHandler(() => false);
    profile.on("will-download", event => event.preventDefault());
    profile.webRequest.onBeforeRequest((request, done) => {
      const allowed = profile === local ? localUrl(request.url) : /^(?:https?|wss?):\/\//i.test(request.url);
      done({ cancel: !allowed && !/^(?:data:|blob:|about:blank$)/i.test(request.url) });
    });
  }
  local.protocol.handle(pageScheme, async request => {
    const url = new URL(request.url), folder = folders.get(url.hostname);
    if (folder && request.method === "GET") try {
      const parts = url.pathname.slice(1).split("/").map(decodeURIComponent);
      if (parts.every(p => p && !p.startsWith(".") && !/[\\/:*?"<>|\x00-\x1f]/.test(p) && !/[ .]$/.test(p)
          && !/^(?:con|nul|aux|prn|com\d|lpt\d)(?:\.|$)/i.test(p)) && asset.test(parts.at(-1)!)) {
        // Validated path segments cannot leave the granted folder; neither may a symlink or junction.
        let file = folder;
        for (const [i, part] of parts.entries()) {
          file = resolve(file, part);
          const entry = await lstat(file);
          if (i < parts.length - 1 ? !entry.isDirectory() : !entry.isFile()) return new Response(null, { status: 404 });
        }
        if (!relative(file, await realpath(file))) return await net.fetch(pathToFileURL(file).href);
      }
    } catch { /* Missing files and invalid URL escapes are not a file-system oracle. */ }
    return new Response(null, { status: 404 });
  });
  contents.on("will-attach-webview", (event, prefs, params) => {
    const valid = params.partition === localPartition ? localUrl(params.src) : params.partition === webPartition && remoteUrl(params.src);
    if (contents.getURL() !== trustedPage || !valid || params.preload || params.webpreferences || params.allowpopups) {
      event.preventDefault();
      return;
    }
    delete prefs.preload;
    Object.assign(prefs, { sandbox: true, contextIsolation: true, nodeIntegration: false, nodeIntegrationInSubFrames: false,
      nodeIntegrationInWorker: false, webviewTag: false, webSecurity: true, allowRunningInsecureContent: false,
      navigateOnDragDrop: false, disableDialogs: true });
  });
  contents.on("did-attach-webview", (_event, guest) => {
    const allowed = guest.session === local ? localUrl : remoteUrl;
    guest.setWindowOpenHandler(() => ({ action: "deny" }));
    guest.on("will-frame-navigate", event => { if (!allowed(event.url) && event.url !== "about:blank") event.preventDefault(); });
    guest.on("will-redirect", event => { if (!allowed(event.url)) event.preventDefault(); });
    guest.on("before-input-event", (event, key) => {
      if (key.type !== "keyDown" || key.key !== "Escape" || contents.isDestroyed()) return;
      event.preventDefault();
      contents.focus();
      contents.sendInputEvent({ type: "keyDown", keyCode: "Escape" });
    });
  });
  contents.once("destroyed", () => { folders.clear(); local.protocol.unhandle(pageScheme); });
  // Only paths resolved by files.read, never an arbitrary path supplied by the web page.
  return async (file: string) => {
    const canonical = await realpath(file);
    if (!/\.html?$/i.test(canonical) || canonical.startsWith("\\\\")) throw new Error("无法预览此 HTML 文件。");
    const id = randomUUID();
    if (folders.size >= 16) folders.delete(folders.keys().next().value!);
    folders.set(id, dirname(canonical));
    return `${pageScheme}://${id}/${encodeURIComponent(basename(canonical))}`;
  };
}
