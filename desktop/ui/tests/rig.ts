// The pytest process owns the desktop service and the synthetic providers. The test-only
// loopback link multiplexes automation and normal service frames without DevTools ports.
import { app, dialog } from "electron";
import { EventEmitter, once } from "node:events";
import { writeSync } from "node:fs";
import { createConnection, type Socket } from "node:net";
import { isAbsolute, relative, resolve, sep } from "node:path";
import { PassThrough, type Readable } from "node:stream";
import { writeHostError } from "../host/errorLog";
import { desktopWindow, previewWindow } from "../host/main";

const MAX_FRAME = 280 * 1024 * 1024;
const inputMethods = new Set([
  "Input.dispatchKeyEvent", "Input.dispatchMouseEvent", "Input.insertText", "Input.dispatchDragEvent",
]);

type Frame = { kind: string; id?: number; method?: string; params?: Record<string, unknown> };

async function* frames(input: Readable): AsyncGenerator<{ value: Frame; header: Buffer; body: Buffer }> {
  let header = Buffer.allocUnsafe(4);
  let body: Buffer | undefined;
  let offset = 0;
  for await (const chunk of input.iterator({ destroyOnReturn: false }) as AsyncIterable<Buffer>) {
    for (let at = 0; at < chunk.length;) {
      const target = body ?? header;
      const copied = chunk.copy(target, offset, at, at + target.length - offset);
      offset += copied;
      at += copied;
      if (offset < target.length) continue;
      offset = 0;
      if (!body) {
        const size = header.readUInt32BE();
        if (size < 1 || size > MAX_FRAME) throw new Error("Invalid test frame size");
        body = Buffer.allocUnsafe(size);
      } else {
        yield { value: JSON.parse(body.toString("utf8")), header, body };
        body = undefined;
        header = Buffer.allocUnsafe(4);
      }
    }
  }
  if (body || offset) throw new Error("Incomplete test frame");
}

function reply(socket: Socket, value: Record<string, unknown>): Promise<void> {
  const body = Buffer.from(JSON.stringify(value));
  const header = Buffer.alloc(4);
  header.writeUInt32BE(body.length);
  return new Promise((done, fail) => socket.write(Buffer.concat([header, body]),
    error => error ? fail(error) : done()));
}

async function testWindow(): Promise<void> {
  const [page, profile, width, height, mode, port] = process.argv.slice(2);
  const work = process.env.WITTYCODE_TEST_WORK;
  const nonce = process.env.WITTYCODE_TEST_RIG_NONCE;
  if (!work || !page || !profile || !nonce || !port) {
    throw new Error("Run the window rig under the managed test runner");
  }
  const socket = createConnection({ host: "127.0.0.1", port: Number(port) });
  await once(socket, "connect");
  socket.on("error", () => app.exit(1));
  socket.write(nonce, "ascii");
  delete process.env.WITTYCODE_TEST_RIG_NONCE;
  const owned = (path: string) => {
    const location = relative(resolve(work), resolve(path));
    return location && location !== ".." && !location.startsWith(`..${sep}`) && !isAbsolute(location);
  };
  if (!owned(profile)) throw new Error("Profile must belong to this test run");
  app.setPath("userData", profile);
  app.setPath("sessionData", profile);
  app.commandLine.appendSwitch("force-device-scale-factor", "1");
  app.commandLine.appendSwitch("disable-renderer-backgrounding");
  app.commandLine.appendSwitch("disable-background-timer-throttling");
  app.commandLine.appendSwitch("disable-gpu-shader-disk-cache");
  app.on("window-all-closed", () => {});
  await app.whenReady();

  const stdin = new PassThrough();
  const peer = Object.assign(new EventEmitter(), {
    stdin, stdout: new PassThrough(), stderr: new PassThrough(), exitCode: null, signalCode: null,
    kill: () => { stdin.end(); return true; },
  });
  let hostLog: Promise<void> | undefined;
  const opened = mode === "preview" ? previewWindow(resolve(page)) : desktopWindow(
    resolve(page), mode === "missing-preload" ? resolve(profile, "missing-preload.js") : resolve(__dirname, "../host/preload.js"),
    peer, resolve(profile, "window.json"), () => {
      hostLog = writeHostError(process.env.WITTYCODE_TEST_PYTHON!, resolve(profile, "../settings.json"), "app.host.disconnected");
    },
  );
  const { win, loaded } = opened;
  // A preview has no service pipe: release the rig's synthetic peer when its window closes.
  const finished = "finished" in opened ? opened.finished : once(win, "closed").then(() => { stdin.end(); });
  const copyCalls = (async () => {
    try {
      for await (const { value } of frames(stdin)) await reply(socket, value);
      if (!socket.destroyed && !socket.writableEnded) await reply(socket, { kind: "rigServiceEnd" });
    } finally {
      peer.emit("close");
    }
  })();
  if (Number(width) > 0 && Number(height) > 0) win.setContentSize(Number(width), Number(height));
  win.removeAllListeners("ready-to-show");
  win.once("ready-to-show", () => win.showInactive());
  win.webContents.setAudioMuted(true);
  const consoleErrors: string[] = [];
  win.webContents.on("console-message", event => {
    if (event.level === "error") consoleErrors.push(event.message);
  });
  const debug = win.webContents.debugger;
  debug.attach("1.3");
  await debug.sendCommand("Emulation.setFocusEmulationEnabled", { enabled: true });
  await loaded;

  async function invoke(method: string, params: Record<string, unknown>): Promise<unknown> {
    if (method === "shutdown") {
      if (!win.isDestroyed()) win.destroy();
      await finished;
      return null;
    }
    if (win.isDestroyed()) throw new Error("Window closed");
    if (method === "evaluate") return win.webContents.executeJavaScript(String(params.source));
    if (method === "reducedMotion") {
      return debug.sendCommand("Emulation.setEmulatedMedia", {
        features: [{ name: "prefers-reduced-motion", value: params.enabled ? "reduce" : "no-preference" }],
      });
    }
    if (method === "reload") return win.loadURL(win.webContents.getURL());
    if (method === "close") return win.close();
    if (method === "resize") return win.setContentSize(Number(params.width), Number(params.height));
    if (method === "isAudioMuted") return win.webContents.isAudioMuted();
    if (method === "disconnectService") {
      stdin.end();
      await copyCalls;
      await hostLog;
      return null;
    }
    if (method === "consoleErrors") return consoleErrors;
    if (method === "nativeHandle") return `0x${win.getNativeWindowHandle().readBigUInt64LE().toString(16)}`;
    if (method === "windowState") return {
      visible: win.isVisible(), maximized: win.isMaximized(), minimized: win.isMinimized(),
      bounds: win.getBounds(), content: win.getContentBounds(), id: win.id,
    };
    if (method === "chooseSound") {
      const path = String(params.path);
      if (!owned(path)) throw new Error("Sound must belong to this test run");
      const original = dialog.showOpenDialog;
      dialog.showOpenDialog = async (window, options?: Electron.OpenDialogOptions) => {
        dialog.showOpenDialog = original;
        if (window !== win || !options?.filters?.some(filter => filter.extensions.includes("wav"))) {
          throw new Error("Expected the native sound picker");
        }
        return { canceled: false, filePaths: [path] };
      };
      return null;
    }
    if (method === "capture") {
      const bounds = params.bounds as Electron.Rectangle | undefined;
      // CDP waits for fresh layout after a language switch, but does not composite webview guests.
      if (bounds && !await win.webContents.executeJavaScript("Boolean(document.querySelector('webview'))")) {
        const shot = await debug.sendCommand("Page.captureScreenshot", { format: "png", clip: { ...bounds, scale: 1 } });
        return shot.data;
      }
      return (await win.webContents.capturePage(bounds)).toPNG().toString("base64");
    }
    if (!inputMethods.has(method)) throw new Error("Unknown test window operation");
    return debug.sendCommand(method, params);
  }

  // The reader must keep forwarding service replies while a test waits for the renderer.
  try {
    for await (const { value, header, body } of frames(socket)) {
      if (value.kind === "rigExit" && win.isDestroyed()) break;
      if (value.kind !== "rigCall") {
        peer.stdout.write(header);
        peer.stdout.write(body);
        continue;
      }
      const { id, method, params = {} } = value;
      void invoke(method ?? "", params).then(
        payload => reply(socket, { kind: "rigReply", id, ok: true, payload: payload ?? null }),
        error => reply(socket, { kind: "rigReply", id, ok: false, payload: String(error) }),
      ).catch(() => app.exit(1));
    }
  } finally {
    if (!win.isDestroyed()) win.destroy();
    await finished;
    await copyCalls;
    peer.stdout.end();
    socket.end(() => {
      // Match the production host's orderly quit after all owned I/O has drained.
      writeSync(2, "test peer drained; requesting Electron quit\n");
      app.quit();
    });
  }
}

void testWindow().catch(error => { console.error(error); app.exit(1); });
