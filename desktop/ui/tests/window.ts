// Real Electron window regression: host and preload are production code; only the model is scripted.
import assert from "node:assert/strict";
import { app, type BrowserWindow } from "electron";
import { execFile, spawn } from "node:child_process";
import { mkdirSync } from "node:fs";
import { readFile, writeFile } from "node:fs/promises";
import { join, resolve } from "node:path";
import { setTimeout as sleep } from "node:timers/promises";
import { promisify } from "node:util";
import { desktopWindow, previewWindow } from "../host/main";

const workspace = process.env.WITTYCODE_TEST_WORK!;
const evidence = process.env.WITTYCODE_TEST_EVIDENCE!;
const started = Number(process.env.WITTYCODE_WINDOW_STARTED);
const [python, page] = process.argv.slice(2);
const mode = process.env.WITTYCODE_WINDOW_MODE === "review" ? "review"
  : process.env.WITTYCODE_WINDOW_MODE === "idle" ? "idle" : "interaction";
const profile = join(workspace, `electron-${mode}`);
const fixture = join(workspace, "home", `window-${mode}`);

async function waitFor<T>(probe: () => Promise<T>, label: string, timeout = 15_000): Promise<NonNullable<T>> {
  const end = performance.now() + timeout;
  do {
    const result = await probe();
    if (result) return result;
    await sleep(20);
  } while (performance.now() < end);
  throw new Error(`Timed out: ${label}`);
}

const runJS = <T>(win: BrowserWindow, js: string): Promise<T> => win.webContents.executeJavaScript(js, true);
const visible = (win: BrowserWindow, selector: string) => runJS<boolean>(win,
  `!!document.querySelector(${JSON.stringify(selector)})?.getClientRects().length`);

async function click(win: BrowserWindow, selector: string, text?: string) {
  const { x, y } = await runJS<{ x: number; y: number }>(win, `(() => {
    const node = [...document.querySelectorAll(${JSON.stringify(selector)})].find(
      node => ${text === undefined ? "true" : `node.textContent === ${JSON.stringify(text)}`});
    if (!node) throw new Error('No matching control to click');
    node.scrollIntoView({block:'center'});
    const r = node.getBoundingClientRect();
    return {x: Math.round(r.x + r.width/2), y: Math.round(r.y + r.height/2)};
  })()`);
  win.webContents.sendInputEvent({ type: "mouseDown", x, y, button: "left", clickCount: 1 });
  win.webContents.sendInputEvent({ type: "mouseUp", x, y, button: "left", clickCount: 1 });
}

async function type(win: BrowserWindow, value: string) {
  await click(win, ".input:enabled");
  await waitFor(() => runJS<boolean>(win, "document.activeElement.matches('.input')"), "composer focus");
  for (const keyCode of value) win.webContents.sendInputEvent({ type: "char", keyCode });
  await waitFor(() => runJS<boolean>(win, `document.querySelector('.input').value === ${JSON.stringify(value)}`), "real text input");
}

async function send(win: BrowserWindow, value: string) {
  await type(win, value);
  await waitFor(() => visible(win, ".send:not(.stop):enabled"), "Send enabled");
  await click(win, ".send:not(.stop):enabled");
}

function invoke<T>(win: BrowserWindow, name: string, params: object = {}) {
  return runJS<T>(win, `window.wittycode.commands[${JSON.stringify(name)}](${JSON.stringify(params)}).then(reply => {
    if (!reply.ok) throw new Error(typeof reply.error === 'string' ? reply.error : '[' + reply.error.ErrorCode + '] ' + reply.error.ErrorMsg);
    return reply.value;
  })`);
}

// Query the OS handle instead of inspecting the favicon or the drawing inside the page.
async function assertWindowIcon(win: BrowserWindow, capture = false) {
  if (process.platform !== "win32") return;
  const handle = win.getNativeWindowHandle();
  const hwnd = handle.length === 8 ? handle.readBigUInt64LE() : handle.readUInt32LE();
  await promisify(execFile)(python, ["-B", "-m", "tests.electron_window_icon", String(hwnd),
    ...(capture ? ["--capture"] : [])], { windowsHide: true, timeout: 6000 });
}

async function history(win: BrowserWindow, count: number) {
  return waitFor(() => runJS<string[] | null>(win, `(() => {
    const turns = [...document.querySelectorAll('.transcript > .turn .body')];
    return turns.length === ${count} ? turns.map(x => x.textContent.trim()) : null;
  })()`), `${count} history turns`);
}

async function main() {
  assert(workspace && evidence && python && page && Number.isFinite(started));
  console.log("Electron window test entry loaded");
  mkdirSync(profile);
  app.setPath("userData", profile);
  app.setPath("sessionData", profile);
  app.on("window-all-closed", () => {});
  await app.whenReady();
  const child = spawn(python, ["-B", "-m", "tests.electron_window_fixture", fixture,
    ...(mode === "review" ? ["--review"] : [])], { stdio: "pipe", windowsHide: true });
  const { win, loaded, finished } = desktopWindow(page, resolve(__dirname, "../host/preload.js"), child);
  const facts: Record<string, unknown> = {};
  const screenshot = async (name: string) => {
    const key = await win.webContents.insertCSS(".ppath, .fp-dir { visibility: hidden !important }");
    try {
      const hidden = await runJS<boolean>(win, `new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() =>
        resolve([...document.querySelectorAll('.ppath, .fp-dir')].every(node => getComputedStyle(node).visibility === 'hidden')))))`);
      assert(hidden, "fixture paths must be hidden before storing a screenshot");
      await writeFile(join(evidence, name), (await win.webContents.capturePage()).toPNG());
    } finally {
      if (!win.isDestroyed()) await win.webContents.removeInsertedCSS(key);
    }
  };
  let initialError: unknown;
  try {
    child.stderr.pipe(process.stderr, { end: false });
    await loaded;
    win.focus();
    await waitFor(() => visible(win, ".input:enabled"), "app ready with an enabled composer");
    const invalid = await runJS<{ ok: boolean; error: { ErrorCode: number; ErrorDetail: string } }>(win,
      "window.wittycode.commands['session.send']({ unexpected: 'private argument' })");
    assert.equal(invalid.ok, false);
    assert.equal(invalid.error.ErrorCode, 400);
    assert.equal(invalid.error.ErrorDetail, "");
    assert(!JSON.stringify(invalid).includes("private argument"));
    if (mode === "review") {
      win.setTitle("WittyCode · 隔离手测");
      if (process.env.WITTYCODE_REVIEW_SMOKE === "1") {
        await assertWindowIcon(win, true);
        facts.native_window_icon = true;
        await waitFor(() => visible(win, ".srow"), "review fixture sidebar row");
        await click(win, ".srow");
        await history(win, 5);
        await send(win, "Try the test window");
        await waitFor(() => runJS<boolean>(win,
          "document.querySelector('.transcript .text.streaming')?.textContent.includes('本地合成回复')"), "scripted review reply streamed");
        await waitFor(() => visible(win, ".transcript .pathref:not(.streaming *)"), "review reply delivered with a file link");
        await waitFor(() => runJS<boolean>(win, "document.querySelector('.st-left')?.textContent.includes('就绪')"), "review reply settled");
        await click(win, ".tb-btn.close");
        facts.review_smoke = true;
      }
      await finished;
      return;
    }
    await type(win, "probe");
    const readyMs = Date.now() - started;
    facts.ready_ms = readyMs;
    assert(readyMs <= 3000, `Composer took ${readyMs} ms`);
    await win.webContents.executeJavaScript("document.querySelector('.input').blur()");
    console.log("Real composer accepted keyboard input", facts.ready_ms);
    if (mode === "idle") {
      const opened = await invoke<{ id: string }>(win, "session.new", { projectId: join(fixture, "proj") });
      assert(opened.id);
      await waitFor(() => runJS<boolean>(win, "document.querySelector('.st-left')?.textContent.includes('就绪')"), "empty session ready");
      assert.equal(await runJS(win, "document.querySelectorAll('.transcript > .turn').length"), 0);
      const idleStarted = Date.now();
      await sleep(30_000);
      facts.idle_ms = Date.now() - idleStarted;
      await writeFile(join(workspace, "collect-memory"), "");
      await waitFor(() => readFile(join(workspace, "memory-sampled"), "ascii").catch(() => ""), "process-tree measurement");
      await writeFile(join(workspace, "window-close-ms"), String(Date.now()));
      await click(win, ".tb-btn.close");
      await finished;
      return;
    }

    await assertWindowIcon(win, true);
    facts.native_window_icon = true;
    const preview = previewWindow(page);
    try {
      await preview.loaded;
      await waitFor(() => visible(preview.win, ".titlebar"), "preview rendered without startup bridge");
      await assertWindowIcon(preview.win);
      assert.equal(await runJS(preview.win, "typeof wittycode + ':' + typeof qt + ':' + typeof require"),
        "undefined:undefined:undefined");
      facts.preview_no_app_bridge = true;
    } finally {
      preview.win.destroy();
    }
    win.focus();
    await waitFor(() => visible(win, ".srow"), "saved sidebar row");
    await click(win, ".srow");
    const first = await history(win, 5);
    assert.equal(first[0], "历史第 08 轮");
    assert.equal(first.at(-1), "历史第 12 轮");
    const scroll = await runJS<{ x: number; y: number }>(win, `(() => {
      const view = document.querySelector('.scroller'); view.scrollTop = 0;
      const r = view.getBoundingClientRect(); return {x: Math.round(r.left + 100), y: Math.round(r.top + 100)};
    })()`);
    win.webContents.sendInputEvent({ type: "mouseWheel", x: scroll.x, y: scroll.y, deltaY: 130, canScroll: true });
    const more = await history(win, 10);
    assert.equal(more[0], "历史第 03 轮");
    assert.deepEqual(more.slice(5), first);
    facts.history_initial_and_more = [first.length, more.length];
    await waitFor(() => visible(win, ".jump"), "jump-to-latest control while reading history");
    await click(win, ".jump");
    await waitFor(() => runJS<boolean>(win, `(() => {
      const el = document.querySelector('.scroller');
      return el.scrollHeight - el.clientHeight - el.scrollTop < 16;
    })()`), "back at the newest turn");
    console.log("Saved history loaded in pages of five and remained interactive");

    await runJS(win, `(() => {
      window.audioPlays = 0;
      const Original = window.Audio;
      window.Audio = function(...args) {
        const audio = new Original(...args);
        audio.addEventListener('playing', () => window.audioPlays++, {once:true});
        return audio;
      };
    })()`);
    assert.deepEqual(await invoke(win, "sounds.preview", { kind: "complete" }), { ok: true });
    await waitFor(() => runJS<boolean>(win, "window.audioPlays > 0"), "sound playback event");
    facts.sound_playing = true;
    console.log("Completion sound reached browser playback");

    await send(win, "check the guide");
    const mark = await waitFor(() => runJS<number>(win, `(() => {
      const viewport = document.querySelector('.scroller').getBoundingClientRect();
      const node = [...document.querySelectorAll('.transcript .text-block')].find(x => x.textContent.includes('window-stream-marker'));
      const area = node?.getBoundingClientRect();
      if (!area || area.top >= viewport.bottom || area.bottom <= viewport.top) return 0;
      return new Promise(resolve => requestAnimationFrame(() => resolve(Date.now())));
    })()`), "stream marker visible in the viewport");
    const streamMs = mark - Number(await readFile(join(fixture, "stream-ms.txt"), "utf8"));
    facts.stream_ms = streamMs;
    assert(streamMs >= 0 && streamMs <= 500, `Stream took ${streamMs} ms`);
    assert(await visible(win, ".transcript .text.streaming"), "marked reply must still be streaming");
    await writeFile(join(fixture, "continue-stream"), "");
    await waitFor(() => runJS<boolean>(win, "document.querySelector('.st-left')?.textContent.includes('就绪')"), "first reply settled");
    const guide = ".transcript > .turn:last-child .pathref";
    await waitFor(() => visible(win, guide), "assistant file reference");
    await click(win, guide, "notes/guide.txt");
    await waitFor(() => runJS<boolean>(win,
      "document.querySelector('.filepanel .fp-text')?.textContent.includes('synthetic file opened by Electron')"), "file rendered in sidebar");
    facts.file_read = true;
    console.log("Stream and file read checked", facts.stream_ms);
    await click(win, "[aria-label='关闭文件面板']");

    await runJS(win, "document.querySelector('.inline-video')?.scrollIntoView({block:'center'})");
    await waitFor(() => runJS<boolean>(win, `document.querySelector('.inline-video img')?.naturalWidth === 96 ||
      !!document.querySelector('.inline-video .inline-media-error')`), "inline video poster decoded");
    assert.equal(await runJS(win, "document.querySelector('.inline-video .inline-media-error')?.textContent ?? ''"), "");
    assert.equal(await runJS(win, "document.querySelector('.inline-video video')"), null);
    assert.equal(await runJS(win, "Object.keys(window.wittycode.commands).some(name => name.startsWith('media.'))"), false);
    await click(win, ".inline-video .fp-video-mute");
    await click(win, ".inline-video .fp-video-play");
    await waitFor(() => runJS<boolean>(win, "document.querySelector('.inline-video video')?.currentTime > 0.1"), "inline MP4 played");
    await click(win, ".inline-video .fp-video-play[aria-label='暂停']");
    await waitFor(() => runJS<boolean>(win, "document.querySelector('.inline-video video')?.paused"), "inline MP4 paused");
    await screenshot("electron-inline-video.png");
    await click(win, ".transcript code.pathref", "colors.mp4");
    await waitFor(() => runJS<boolean>(win, "document.querySelector('.filepanel video')?.videoWidth === 96"), "side MP4 decoded");
    assert.equal(await runJS(win, "document.querySelector('.inline-video video')"), null);
    const seek = await runJS<{ x: number; y: number }>(win, `(() => {
      const rect = document.querySelector('.filepanel .fp-video-time').getBoundingClientRect();
      return { x: Math.round(rect.left + rect.width * 0.8), y: Math.round(rect.top + rect.height / 2) };
    })()`);
    win.webContents.sendInputEvent({ type: "mouseDown", ...seek, button: "left", clickCount: 1 });
    win.webContents.sendInputEvent({ type: "mouseUp", ...seek, button: "left", clickCount: 1 });
    await waitFor(() => runJS<boolean>(win, `(() => {
      const video = document.querySelector('.filepanel video'); return video?.paused && !video.seeking && video.currentTime > 1.2;
    })()`), "side MP4 sought while paused");
    await screenshot("electron-side-video.png");
    await click(win, "[aria-label='关闭文件面板']");
    await waitFor(() => runJS<boolean>(win, "!document.querySelector('video')"), "video closed");
    facts.native_video = { poster: true, play: true, pause: true, seek: true, replacement: true };

    await send(win, "start work and stop");
    await waitFor(() => runJS<boolean>(win, "document.querySelector('.transcript')?.textContent.includes('cancel this reply')"), "active second turn streamed");
    await click(win, ".send.stop");
    await waitFor(() => runJS<boolean>(win, "document.querySelector('.st-left')?.textContent.includes('就绪')"), "cancel has settled");
    facts.cancelled = true;
    await click(win, ".tab.current .tab-x");
    await waitFor(async () => !(await visible(win, ".tab.current")), "saved session closed");
    await click(win, ".srow");
    await waitFor(() => runJS<boolean>(win,
      "document.querySelector('.transcript')?.textContent.includes('window-stream-marker')"), "same answer after reopening saved session");
    const { id } = await invoke<{ id: string }>(win, "session.openSaved", { id: "cg:history", projectId: join(fixture, "proj") });
    facts.closed_and_reopened = true;
    await screenshot("electron-window.png");

    // Disconnect while the model is held. The existing child cannot be used, and no replacement is started.
    await send(win, "hold this request");
    await waitFor(() => runJS<boolean>(win, "document.querySelector('.transcript')?.textContent.includes('pending reply')"), "active in-flight request");
    const sent = await readFile(join(fixture, "sends.txt"), "ascii");
    assert.equal(sent, "send\nsend\nsend\n");
    const broken = Date.now();
    assert(child.kill());
    const noticed = await waitFor(() => runJS<number>(win,
      "document.querySelector('.statusbar')?.textContent.includes('未重新发送') ? Date.now() : 0"), "disconnect notice");
    facts.notice_ms = noticed - broken;
    assert(noticed - broken <= 2000, "disconnect notice exceeded 2 seconds");
    assert(await visible(win, ".input:disabled"));
    await assert.rejects(invoke(win, "session.send", { id, text: "must not send after disconnect" }), /\[503\].*disconnected/);
    assert.equal(await readFile(join(fixture, "sends.txt"), "ascii"), sent);
    facts.sends_before_and_after_disconnect = [3, 3];
    console.log("Disconnect surfaced", facts.notice_ms);

    const closeAt = Date.now();
    win.close();
    const confirmQuit = '[role="dialog"] .dialog-btns button:last-child';
    await waitFor(() => visible(win, confirmQuit), "quit confirmation with active session");
    await click(win, confirmQuit);
    await finished;
    facts.window_and_service_exit_ms = Date.now() - closeAt;
  } catch (error) {
    initialError = error;
    if (!win.isDestroyed()) await screenshot("electron-diagnostic.png").catch(() => undefined);
  } finally {
    if (!win.isDestroyed()) win.destroy();
    await finished;
    await writeFile(join(evidence, `window-${mode}.json`), JSON.stringify(facts, null, 2));
  }
  if (initialError) throw initialError;
}

void main().then(() => app.exit(0), (failure: unknown) => { console.error(failure); app.exit(1); });
