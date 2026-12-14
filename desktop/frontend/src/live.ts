import { t } from "./lib/locale.ts";
// Production page binding: actions always call the desktop bridge, including before app.init.
import type { StoreApi } from "zustand";
import type { PageCommands, Store } from "../page/state";
import { initializePage } from "../page/startup";
import { confirmClose, confirmDeleteProvider, confirmQuit, confirmRemoveProject } from "./lib/pageDialogs";
import { connectTransport, liveCall } from "./liveBridge";
import { applyEvent, applyInit, chatgptView, clampCompactAt, clampMaskAt, clampMaskKeep, selectWhenKnown, settingsFields } from "../page/reducer";
import { ElectronTransport, localFailure, type Transport } from "./transport";
import { messageOf } from "./lib/errors";
import { webAddress } from "./lib/pathref";
import { baseModelForChoice, savedPlanSpeed } from "./lib/models";
import { installBackendRegistry } from "./lib/sources";
import type { ApiProvider, AttachmentView, ProviderDraft } from "../types";
import type { AttachmentsResult, FileUpload, HandoffChoice, SendOver, SettingKey, SettingValue, VideoUpdate } from "../protocol";

/** Python does not even look at a file above this (core/attachments.py MAX_SOURCE_BYTES), so it is not read here either. */
const MAX_FILE_BYTES = 64 * 1024 * 1024;
const EXTERNAL = /^(https?:|mailto:)/i;
const FAILED = Symbol("failed");
/** The ChatGPT account is read again at most this often: asking on every hover would be a request each time. */
const PLAN_USAGE_EVERY_MS = 20_000;

export function desktopPage(store: StoreApi<Store<File>>) {
  let planUsageAsked = 0;

  const { getState: get, setState: set, subscribe } = store;
  const say: Store<File>["say"] = (text) => get().say(text);

  /** A call whose failure the user only needs to read about: the message goes to the status bar, nothing else happens. */
  async function attempt<T>(call: Promise<T>): Promise<T | typeof FAILED> {
    try {
      return await call;
    } catch (error) {
      say(messageOf(error));
      return FAILED;
    }
  }

  function start(): void {
    if (!window.wittycode) {
      set({ bootError: localFailure("app.host.bridge") });
      return;
    }
    void installLive(new ElectronTransport(window.wittycode));
  }

  /** The title bar is live at once; open-session deltas need the tab ids from app.init first. */
  async function installLive(transport: Transport): Promise<void> {
    connectTransport(transport);
    guardLinks();
    await initializePage({
      listen: receive => transport.onEvent(receive),
      load: () => liveCall("app.init", {}),
      snapshot: init => {
        installBackendRegistry(init.backendRegistry);
        set(s => applyInit(s, init));
      },
      deliver: onEvent,
      ready: () => set({ ready: true, bootError: null }),
      failed: error => set({ bootError: messageOf(error) }),
    });
  }

  const videoViews = new Map<string, (frame: VideoUpdate) => void>();
  let desktopAudio: HTMLAudioElement | undefined;

  function onEvent(name: string, payload: unknown): void {
    if (name === "host.disconnected" && window.wittycode) {
      desktopAudio?.pause();
      desktopAudio = undefined;
      set({ backendDisconnected: (payload as { text: string }).text });
      return;
    }
    if (name === "host.audio" && window.wittycode) {
      desktopAudio?.pause();
      desktopAudio = undefined;
      const { src } = payload as { src: string | null };
      if (!src) return;
      const audio = desktopAudio = new Audio(src);
      audio.volume = 0.7;
      void audio.play().catch(() => {
        if (desktopAudio !== audio) return;
        audio.pause();
        desktopAudio = undefined;
        say(t("live.sound_error"));
      });
      return;
    }
    if (name === "files.video") {
      const frame = payload as VideoUpdate;
      videoViews.get(frame.token)?.(frame);
      return;
    }
    const before = get();
    const { patch, effects } = applyEvent(before, name, payload);
    if (Object.keys(patch).length) {
      const settings = before.landing.settings;
      const base = settings && patch.models && baseModelForChoice(before.models, settings.model);
      if (base && settings && base.id !== settings.model && !savedPlanSpeed(settings.model) && !baseModelForChoice(patch.models!, settings.model)) {
        set({ ...patch, landing: { ...before.landing, settings: { ...settings, model: base.id } } });
      } else set(patch);
    }
    for (const effect of effects) {
      if (effect.kind === "notice") say(effect.text);
      else get().quit();
    }
  }

  /** Only conversation web links open in the inspector; system/account links keep their external action. */
  function guardLinks(): void {
    const follow = (event: MouseEvent) => {
      const link = event.composedPath().find((node) => node instanceof Element && node.matches("a[href]"));
      if (!(link instanceof Element)) return;
      event.preventDefault();
      if (event.type === "auxclick" && event.button !== 1) return;
      const url = link.getAttribute("href") ?? "";
      if (link.hasAttribute("data-web-preview") && webAddress(url) && get().currentId && !event.ctrlKey && !event.metaKey && event.button === 0) {
        void get().openFile(url);
      } else if (EXTERNAL.test(url)) void attempt(liveCall("shell.openExternal", { url }));
    };
    document.addEventListener("click", follow, true);
    document.addEventListener("auxclick", follow, true);
  }

  function encode(file: File): Promise<FileUpload> {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => {
        const url = String(reader.result);
        resolve({ name: file.name, type: file.type, data: url.slice(url.indexOf(",") + 1) });
      };
      reader.onerror = () => reject(new Error(t("live.file_error", { name: file.name })));
      reader.readAsDataURL(file);
    });
  }

  /** What Python took goes into the composer; what it refused, it says why. */
  function admitted(id: string, result: AttachmentsResult): void {
    if (result.added.length) get().patchSession(id, (s) => ({ ...s, attachments: [...s.attachments, ...result.added] }));
    if (result.rejected) say(result.rejected);
    else if (result.over) say(result.over); // allowed: the user hears by how much, and is asked when they send
  }

  /** The message has more attachments than a message usually holds: say by how much and let the user decide. Enter does not
   *  confirm (it is what sent the message a moment ago); the cancel button has the focus. */
  function askToSendOver(over: SendOver, send: () => void): void {
    get().openDialog({
      title: t("live.over"),
      body: t("live.over_detail", { detail: over.text }),
      confirmLabel: t("live.send_anyway"),
      noEnter: true,
      onConfirm: send,
    });
  }

  async function setting(key: SettingKey, value: SettingValue): Promise<void> {
    const view = await attempt(liveCall("settings.set", { key, value }));
    if (view !== FAILED) set(settingsFields(view));
  }

  /** Changing the engine of a conversation that has attachments: which of them go along is the user's call, one by one
   *  (Python changes nothing until it is told which). Cancel (or Esc) leaves the conversation where it is. */
  function askWhichAttachments(id: string, model: string, choice: HandoffChoice): void {
    const label = model === "fusion" ? "Fusion" : get().models.find((m) => m.id === model)?.label ?? model;
    const n = choice.attachments.length;
    get().openDialog({
      title: t("live.carry", { target: label }),
      body: t("live.carry_hint", { count: n, target: label, files: choice.limits.files, mb: Math.floor(choice.limits.bytes / 1024 / 1024), drafts: choice.drafts.count ? t("live.drafts", { count: choice.drafts.count }) : "" }),
      confirmLabel: t("live.switch"),
      onConfirm: () => undefined,
      carry: {
        choice,
        onPick: (attachments, overLimit) =>
          void attempt(liveCall("session.choose", overLimit ? { id, field: "model", value: model, attachments, overLimit } : { id, field: "model", value: model, attachments })),
      },
    });
  }

  const withoutStatus = (p: ApiProvider): ProviderDraft => {
    const draft = { ...p };
    delete draft.status;
    return draft;
  };

  function naturalSize(url: string): Promise<{ width?: number; height?: number }> {
    return new Promise((resolve) => {
      const img = new Image();
      img.onload = () => resolve(img.naturalWidth ? { width: img.naturalWidth, height: img.naturalHeight } : {});
      img.onerror = () => resolve({});
      img.src = url;
    });
  }

  /** The lightbox opens on the thumbnail at once; the whole picture replaces it when Python has sent it. */
  async function showWhole(shown: AttachmentView): Promise<void> {
    const id = get().currentId;
    if (!id) return;
    const r = await attempt(liveCall("attachments.full", { id, attachmentId: shown.id }));
    if (r === FAILED || !r.url) return;
    const size = await naturalSize(r.url);
    if (get().currentId === id && get().lightbox === shown) set({ lightbox: { ...shown, url: r.url, ...size } });
  }

  /** Resolves when the page has heard of the conversation (Python announces a new one with its own events), or after a while. */
  function known(id: string): Promise<void> {
    return new Promise((resolve) => {
      if (get().sessions[id]) return resolve();
      const stop = () => {
        off();
        window.clearTimeout(timer);
        resolve();
      };
      const off = subscribe((s) => {
        if (s.sessions[id]) stop();
      });
      const timer = window.setTimeout(stop, 5000);
    });
  }

  function liveActions(): PageCommands<File> {
    const opening = new Set<string>(); // saved rows on their way open: a double click opens them once
    const sending = new Set<string>(); // conversations whose message is on its way
    // How many times the conversation on show has changed. A slow open (an engine's process takes a second or two) answers late;
    // when the user has gone elsewhere meanwhile, the answer must not take them back to the new tab.
    let moved = 0;
    subscribe((now, before) => {
      if (now.currentId !== before.currentId) moved++;
    });
    /** Show the conversation a call opened, unless the user has changed tabs since they asked for it. */
    const showOpened = (id: string, movedBefore: number) => {
      if (moved === movedBefore || get().currentId === id) set(selectWhenKnown(get(), id));
    };
    return {
      minimizeWindow: () => void attempt(liveCall("window.minimize")),
      toggleMaximize: async () => {
        const maximized = await attempt(liveCall("window.toggleMaximize"));
        if (maximized !== FAILED) set({ maximized });
      },
      quit: () => confirmQuit(get(), () => void attempt(liveCall("window.close"))),

      openSaved: async (id) => {
        const st = get();
        if (st.tabs.includes(id)) return set({ currentId: id, pendingSelect: null });
        const row = st.sessions[id];
        if (!row || opening.has(id)) return;
        opening.add(id);
        const movedBefore = moved;
        try {
          const r = await attempt(liveCall("session.openSaved", { id, projectId: row.projectId, title: row.title }));
          if (r !== FAILED && r.id) showOpened(r.id, movedBefore);
        } finally {
          opening.delete(id);
        }
      },
      createSession: async (projectId) => {
        const movedBefore = moved;
        const { settings, fusion } = get().landing;
        const r = await attempt(liveCall("session.new", { projectId, ...(settings ? { settings } : {}), ...(fusion ? { fusion: true } : {}) }));
        if (r === FAILED || !r.id) return null;
        showOpened(r.id, movedBefore);
        set({ lastProject: projectId });
        await known(r.id);
        return r.id;
      },
      reorderSession: (projectId, id, targetId, after) => void attempt(liveCall("session.reorder", { projectId, id, targetId, after })),
      reorderProject: (id, targetId, after) => void attempt(liveCall("project.reorder", { id, targetId, after })),
      setSessionPinned: (projectId, id, pinned) => void attempt(liveCall("session.pin", { projectId, id, pinned })),
      archiveSession: async (id) => {
        const s = get().sessions[id];
        if (s && (s.mark === "running" || s.mark === "attention")) return say(t("live.archive_running"));
        const r = await attempt(liveCall("session.archive", { id }));
        if (r !== FAILED && r.ok) say(t("live.archived"));
      },
      unarchiveSession: (id) => void attempt(liveCall("session.unarchive", { id })),
      setSessionTitle: (id, title) => void attempt(liveCall("session.rename", { id, title })),
      closeTab: (id, force = false) => {
        const close = () => void attempt(liveCall("session.close", { id }));
        if (force) close();
        else confirmClose(get(), id, close);
      },
      reconnect: (id) => void attempt(liveCall("session.reconnect", { id })),
      unqueue: (id, queueId) => void attempt(liveCall("session.unqueue", queueId ? { id, queueId } : { id })),
      editQueued: async (id, queueId, text) => {
        const r = await attempt(liveCall("session.editQueued", { id, queueId, text }));
        if (r !== FAILED && !r.ok) say(t("live.not_edited"));
      },
      sendQueued: async (id, queueId) => {
        const r = await attempt(liveCall("session.sendQueued", { id, queueId }));
        if (r !== FAILED && !r.ok && !get().sessions[id]?.queued?.some((m) => m.id === queueId)) say(t("live.sent"));
      },
      openFile: async (ref, how = "panel") => {
        const id = get().currentId;
        if (!id || !get().sessions[id]?.mark) return;
        const webUrl = webAddress(ref);
        if (how !== "panel") {
          if (webUrl) {
            if (how === "default") await attempt(liveCall("shell.openExternal", { url: webUrl }));
            return;
          }
          const r = await attempt(liveCall("files.open", { id, path: ref, how }));
          if (r !== FAILED && r.message) say(r.message);
          return;
        }
        // The panel opens at once with what is being asked for; the file replaces the wait (or the sentence says why not).
        const watched = get().agentPanel;
        const request = { sessionId: id, ref, status: "loading" } as const;
        set({ agentPanel: null, agentTurns: [], agentHistory: undefined, filePanel: request });
        if (watched) void attempt(liveCall("agents.unwatch", { id: watched.sessionId }));
        if (webUrl) {
          set({ filePanel: { sessionId: id, ref, status: "ready", webUrl } });
          return;
        }
        try {
          const file = await liveCall("files.read", { id, path: ref });
          if (get().filePanel === request) set({ filePanel: { sessionId: id, ref, status: "ready", file } });
        } catch (error) {
          if (get().filePanel === request) set({ filePanel: { sessionId: id, ref, status: "error", error: messageOf(error) } });
        }
      },
      refreshPlanUsage: async () => {
        const now = Date.now();
        if (now - planUsageAsked < PLAN_USAGE_EVERY_MS) return;
        planUsageAsked = now;
        try {
          set({ chatgpt: await liveCall("chatgpt.account") });
        } catch {
          /* the figures stay as they were; the badge says why it has none */
        }
      },
      filePage: async (ref, page, width, reportError) => {
        const id = get().currentId;
        if (!id) return null;
        try {
          return (await liveCall("files.page", { id, path: ref, page, width })).url;
        } catch (error) {
          if (reportError) throw error;
          return null;
        }
      },
      inlineImage: (id, path) => liveCall("files.inlineImage", { id, path }),
      inlineVideoPoster: (id, path, width) => liveCall("files.inlineVideoPoster", { id, path, width }),
      fileVideo: (params) => liveCall("files.video", params),
      watchVideo: (token, receive) => {
        videoViews.set(token, receive);
        return () => { if (videoViews.get(token) === receive) videoViews.delete(token); };
      },
      closeFile: () => set({ filePanel: null }),
      copyPath: async (ref) => {
        const id = get().currentId;
        if (!id) return;
        const r = await attempt(liveCall("files.resolve", { id, path: ref }));
        if (r === FAILED) return;
        try {
          await navigator.clipboard.writeText(r.path);
          say(t("live.path_copied", { path: r.path }));
        } catch {
          say(t("live.path_failed", { path: r.path }));
        }
      },
      showPathMenu: (ref, x, y) => set({ pathMenu: { ref, x, y } }),
      hidePathMenu: () => set({ pathMenu: null }),
      openAgent: async (sessionId, agentId) => {
        const panel = { sessionId, agentId };
        set({ agentPanel: panel, agentTurns: [], agentHistory: undefined, filePanel: null });
        const r = await attempt(liveCall("agents.watch", { id: sessionId, agentId }));
        if (get().agentPanel !== panel) return;
        if (r === FAILED) set({ agentPanel: null, agentTurns: [], agentHistory: undefined });
        else if (r.needsPreparation) get().openDialog({
          title: t("live.index"), body: t("live.index_hint"),
          confirmLabel: t("live.index_now"), onConfirm: () => {
            if (get().agentPanel === panel) get().reconnect(`${sessionId}::${agentId}`);
          },
        });
      },
      closeAgent: () => {
        const panel = get().agentPanel;
        set({ agentPanel: null, agentTurns: [], agentHistory: undefined });
        if (panel) void attempt(liveCall("agents.unwatch", { id: panel.sessionId }));
      },
      transferFusionExpert: async (id, agentId, model, role) => {
        const result = await attempt(liveCall("fusion.transferExpert", { id, agentId, model, role }));
        if (result !== FAILED && result.ok) get().say(t("live.transferred"));
      },
      resumeFusionExpert: async (id, agentId) => {
        const result = await attempt(liveCall("fusion.resumeExpert", { id, agentId }));
        if (result !== FAILED) get().say(result.ok ? t("live.resume") : t("live.cannot_resume"));
      },
      authorizeFusionModel: async (id, model) => {
        const result = await attempt(liveCall("fusion.authorizeModel", { id, model }));
        if (result !== FAILED) get().say(result.ok ? t("live.granted") : t("live.authorized"));
      },
      changeFusionMain: async (id, model) => {
        const result = await attempt(liveCall("fusion.changeMain", { id, model }));
        if (result !== FAILED) get().say(result.ok ? t("live.changed") : t("live.unchanged"));
      },
      addProject: () => void attempt(liveCall("project.add", {})),
      removeProject: (id) => confirmRemoveProject(get(), id, () => void attempt(liveCall("project.remove", { id }))),
      refreshProjects: async (id) => {
        if ((await attempt(liveCall("project.refresh", id ? { id } : {}))) !== FAILED) say(t("live.refreshed"));
      },
      revealProject: (id) => void attempt(liveCall("project.reveal", { id })),

      attachFiles: async (id, files) => {
        const big = files.filter((f) => f.size > MAX_FILE_BYTES);
        if (big.length) say(t("live.too_big", { files: big.map((f) => t("common.quoted", { text: f.name })).join(t("common.list_separator")) }));
        const rest = files.filter((f) => f.size <= MAX_FILE_BYTES);
        if (rest.length === 0) return;
        let uploads: FileUpload[];
        try {
          uploads = await Promise.all(rest.map(encode));
        } catch (error) {
          return say(messageOf(error));
        }
        const r = await attempt(liveCall("attachments.add", { id, files: uploads }));
        if (r !== FAILED) admitted(id, r);
      },
      pickAttachments: async (id) => {
        const r = await attempt(liveCall("attachments.pick", { id }));
        if (r !== FAILED) admitted(id, r);
      },
      removeAttachment: async (id, attachmentId) => {
        if ((await attempt(liveCall("attachments.remove", { id, attachmentId }))) === FAILED) return;
        get().patchSession(id, (s) => ({ ...s, attachments: s.attachments.filter((a) => a.id !== attachmentId) }));
      },
      send: async (id, how) => {
        const s = get().sessions[id];
        if (!s || sending.has(id)) return;
        // A session that is still connecting takes the message too (Python keeps it and sends it when ready), and so does
        // one whose turn is running: queued behind the turn, or given to it, as `how` says.
        const running = s.mark === "running" || s.mark === "attention";
        if (s.mark !== "ready" && s.mark !== "opening" && !running) return say(t("live.reconnect"));
        const text = s.draft;
        const attachmentIds = s.attachments.map((a) => a.id);
        if (!text.trim() && attachmentIds.length === 0) return;
        // The turn waits for the answer to a question card: a message typed now would only queue behind it, and the user
        // would believe they had answered. The words stay in the box.
        if (running && s.turns.at(-1)?.prompts?.some((p) => p.kind === "question" && p.status === "pending")) {
          return say(t("live.question"));
        }
        // More attachments than a message usually holds is the user's call: Python sends nothing and says by how much, the
        // page asks, and sends the same message again with the user's word (`confirmOver`).
        const submit = async (confirmOver: boolean): Promise<void> => {
          if (sending.has(id)) return;
          sending.add(id);
          try {
            const r = await attempt(
              liveCall("session.send", { id, text, attachmentIds, ...(confirmOver ? { confirmOver } : {}), ...(running ? { how: how ?? get().followUp } : {}) }),
            );
            if (r === FAILED || r.prepared) return; // The handoff acceptance event already moved the draft into the timeline.
            if (!r.ok && r.over) return askToSendOver(r.over, () => void submit(true));
            // What was typed while the message was on its way stays.
            get().patchSession(id, (x) => ({ ...x, draft: x.draft === text ? "" : x.draft, attachments: x.attachments.filter((a) => !attachmentIds.includes(a.id)) }));
          } finally {
            sending.delete(id);
          }
        };
        await submit(false);
      },
      stop: (id) => void attempt(liveCall("session.stop", { id })),
      compact: async (id) => {
        const r = await attempt(liveCall("session.compact", { id }));
        if (r !== FAILED && r.text) say(r.text);
      },
      startGoal: async (id, text) => {
        const r = await attempt(liveCall("session.goal", { id, text }));
        if (r !== FAILED && r.text) say(r.error ?? r.text);
      },
      refreshSkills: async (id) => {
        try {
          set({ skills: (await liveCall("skills.list", id ? { id } : {})).items });
        } catch {
          /* the menu keeps what it had */
        }
      },
      choose: async (field, value) => {
        const id = get().currentId;
        if (!id) return get().chooseLanding(field, value);
        const r = await attempt(liveCall("session.choose", { id, field, value }));
        if (r !== FAILED && id && r.choose) askWhichAttachments(id, value, r.choose);
      },
      setDefault: (field, value) => void attempt(liveCall("session.choose", { field, value })),
      setModelsVisible: async (ids, visible) => {
        const view = await attempt(liveCall("models.setVisible", { ids, visible }));
        if (view !== FAILED) set(settingsFields(view));
      },
      // A sub-agent's panel shows its run under the id "<conversation>::<agent>": the answer goes to that agent.
      answerPermission: (id, promptId, value) => {
        const [cid, agentId] = id.split("::");
        void attempt(liveCall("session.answerPermission", agentId ? { id: cid!, agentId, promptId, value } : { id, promptId, value }));
      },
      approvePlan: async (id, planId) => {
        const result = await attempt(liveCall("session.approvePlan", { id, planId }));
        if (result !== FAILED && !result.ok) say(t("live.plan_changed"));
      },
      answerQuestion: (id, promptId, answers) => {
        const [cid, agentId] = id.split("::");
        void attempt(liveCall("session.answerQuestion", agentId ? { id: cid!, agentId, promptId, answers } : { id, promptId, answers }));
      },

      setUiLanguage: (language) => void setting("uiLanguage", language),
      setTheme: (theme) => void setting("theme", theme),
      setFontScale: (scale) => void setting("fontScale", scale),
      setFollowUp: (how) => void setting("followUp", how),
      setMaxOpen: (n) => void setting("maxOpen", Math.max(1, Math.min(16, n))),
      setMaxSteps: (n) => void setting("maxSteps", n),
      setReconnectInterval: (n) => void setting("reconnectInterval", n),
      setReconnectLimit: (n) => void setting("reconnectLimit", n),
      setMemoryEnabled: (on) => void setting("memoryEnabled", on),
      setMemoryRecall: (on) => void setting("memoryRecall", on),
      setMemoryCapture: (on) => void setting("memoryCapture", on),
      setMemoryCurate: (on) => void setting("memoryCurate", on),
      setMemoryEngines: (engines) => void setting("memoryEngines", engines),
      setCompactAuto: (on) => void setting("compactAuto", on),
      setFusionSetting: (key, value) => void setting(key, value),
      setThinkChinese: (on) => void setting("thinkChinese", on),
      setLanguage: (key, value) => void setting(key, value),
      setSoundEnabled: (on) => void setting("soundEnabled", on),
      setSoundPath: (key, path) => void setting(key, path),
      pickSound: async (kind) => {
        const view = await attempt(liveCall("sounds.pick", { kind }));
        if (view !== FAILED) set(settingsFields(view));
      },
      previewSound: (kind) => void attempt(liveCall("sounds.preview", { kind })),
      setCompactAt: (percent) => void setting("compactAt", clampCompactAt(percent)),
      setMaskAuto: (on) => void setting("maskAuto", on),
      setMaskKeep: (turns) => void setting("maskKeep", clampMaskKeep(turns)),
      setMaskAt: (percent) => void setting("maskAt", clampMaskAt(percent)),
      setDevinPath: (path) => void setting("devinPath", path),
      setSidebarWidth: (px, commit = false) => {
        set({ sidebarWidth: px });
        if (commit) void setting("sidebarWidth", Math.round(px));
      },
      setConversationWidth: (px, commit = false) => {
        set({ conversationWidth: px });
        if (commit) void setting("conversationWidth", Math.round(px));
      },
      setInspectorWidth: (px) => {
        set({ inspectorWidth: px });
        void setting("inspectorWidth", px);
      },

      saveProvider: async (draft) => {
        try {
          const saved = await liveCall("providers.save", { draft: withoutStatus(draft) });
          set((s) => ({ providers: s.providers.some((p) => p.id === saved.id) ? s.providers.map((p) => (p.id === saved.id ? saved : p)) : [...s.providers, saved] }));
          say(t("live.saved", { name: saved.name, count: saved.models.length }));
          return true;
        } catch (error) {
          say(messageOf(error));
          return false;
        }
      },
      removeProvider: (id) =>
        confirmDeleteProvider(get(), id, async (p) => {
          if ((await attempt(liveCall("providers.remove", { id }))) === FAILED) return;
          set((s) => ({ providers: s.providers.filter((x) => x.id !== id), providerEdit: null }));
          say(t("live.deleted", { name: p.name }));
        }),
      testProvider: async (id) => {
        const p = get().providers.find((x) => x.id === id);
        if (!p) return;
        const show = (status: ApiProvider["status"]) => set((s) => ({ providers: s.providers.map((x) => (x.id === id ? { ...x, status } : x)) }));
        show({ busy: true });
        const r = await attempt(liveCall("providers.test", { draft: withoutStatus(p) }));
        show(r === FAILED ? p.status : { ok: r.ok, text: r.error ?? r.text });
      },
      devinLogin: async () => {
        const before = get().devin;
        set({ devin: { ...before, auth: "signing-in" } });
        const devin = await attempt(liveCall("devin.login"));
        if (devin === FAILED) return set({ devin: before });
        set({ devin });
        if (devin.auth === "signed-in") say(t("live.devin_login", { email: devin.email ? t("live.email", { email: devin.email }) : "", plan: devin.plan ? t("live.plan", { plan: devin.plan }) : "" }));
      },
      devinCancel: async () => {
        const devin = await attempt(liveCall("devin.cancelLogin"));
        if (devin !== FAILED) set({ devin });
      },
      devinLogout: async () => {
        const devin = await attempt(liveCall("devin.logout"));
        if (devin === FAILED) return;
        set({ devin });
        say(t("live.devin_logout"));
      },
      devinEnable: async (on) => {
        const devin = await attempt(liveCall("devin.setEnabled", { on }));
        if (devin !== FAILED) set({ devin });
      },
      chatgptLogin: async (options) => {
        const before = get().chatgpt;
        set({ chatgpt: chatgptView({ ...before, signingIn: true }) });
        const chatgpt = await attempt(liveCall("chatgpt.login", options ?? {}));
        if (chatgpt === FAILED) return set({ chatgpt: before });
        set({ chatgpt: chatgptView(chatgpt) });
        if (chatgpt.auth === "signed-in") say(chatgpt.planEnabled ? t("live.plan_login", { email: chatgpt.email }) : t("live.plan_denied"));
      },
      chatgptCancel: async () => {
        const chatgpt = await attempt(liveCall("chatgpt.cancelLogin"));
        if (chatgpt !== FAILED) set({ chatgpt: chatgptView(chatgpt) });
      },
      chatgptLogout: async (clientId) => {
        const chatgpt = await attempt(liveCall("chatgpt.logout", clientId ? { clientId } : {}));
        if (chatgpt === FAILED) return;
        set({ chatgpt: chatgptView(chatgpt) });
        say(t("live.plan_logout"));
      },
      chatgptUse: async (clientId) => {
        const chatgpt = await attempt(liveCall("chatgpt.use", { clientId }));
        if (chatgpt !== FAILED) set({ chatgpt: chatgptView(chatgpt) });
      },
      chatgptEnable: async (on) => {
        const chatgpt = await attempt(liveCall("chatgpt.setEnabled", { on }));
        if (chatgpt !== FAILED) set({ chatgpt: chatgptView(chatgpt) });
      },
      chatgptWelcome: async () => {
        set({ chatgpt: { ...get().chatgpt, welcomed: true } });
        const chatgpt = await attempt(liveCall("chatgpt.welcomed"));
        if (chatgpt !== FAILED) set({ chatgpt: chatgptView(chatgpt) });
      },
      recheckDevin: async () => {
        const devin = await attempt(liveCall("devin.account"));
        if (devin === FAILED) return;
        set({ devin });
        say(devin.cli === "missing" ? t("live.devin_missing") : t("live.devin_found"));
      },
      openLightbox: (a) => {
        set({ lightbox: a });
        if (a?.kind === "image") void showWhole(a);
      },
    };
  }

  return { commands: liveActions(), start };
}
