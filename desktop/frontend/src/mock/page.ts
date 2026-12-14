// Design review only: local fixtures and actions, never installed in the production window.
import type { StoreApi } from "zustand";
import type { PageCommands, Store } from "../../page/state";
import type { ApiProvider, FileView, ModelChoice, Session, SkillItem, SwitchBlock, Turn } from "../../types";
import type { QuestionAnswer, SavedRow } from "../../protocol";
import { mockBridge as bridge } from "./bridge";
import { settingsForModel } from "../lib/sessionSettings";
import { confirmClose, confirmDeleteProvider, confirmQuit, confirmRemoveProject } from "../lib/pageDialogs";
import {
  API_PROVIDERS,
  CHATGPT_ACCOUNT,
  CHATGPT_MODELS,
  DEVIN_ACCOUNT,
  DEVIN_MODELS,
  OPEN_TABS,
  PROJECTS,
  SESSIONS,
  modelsOfProvider,
} from "./data";
import { MOCK_MEMORY_LATEST, MOCK_PENDING } from "./memory";
import { readFiles } from "./attachments";
import { cancelRun, runTurn, settlePrompt } from "./simulator";
import { engineOfSession, engineOfSource, findModel, runtimeEngineLabel } from "../lib/models";
import { fusionEffort } from "../lib/fusionReasoning";
import { memoryEngines, sourceOf } from "../lib/sources";
import { handoffOf } from "../lib/handoff";
import { frontOfPartition, pinnedOrder, sameSessionPartition } from "../../page/sessionOrder";
import { moveBefore, orderProjects } from "../lib/projectOrder";
import { effortLabel, permissionsFor } from "../lib/vocab";
import { COMPACT_AT_DEFAULT, DEFAULT_RECONNECT_INTERVAL, DEFAULT_RECONNECT_LIMIT, MASK_AT_DEFAULT, MASK_KEEP_DEFAULT, clampCompactAt, clampMaskAt, clampMaskKeep, type LiveData } from "../../page/reducer";

/** The skills and commands the design page shows after a slash (the live app reads the user's files). */
const DEMO_SKILLS: SkillItem[] = [
  { name: "summarize-diff", description: "总结暂存区的改动，三五条要点（演示）", hint: "", kind: "skill", source: "project" },
  { name: "code-review", description: "按清单审一遍这个分支（演示）", hint: "<分支>", kind: "command", source: "personal" },
];

/** The ChatGPT plan's models, Devin's, and those of the user's API providers: the one list the model menu and the settings use. */
export function buildModels(providers: ApiProvider[]): ModelChoice[] {
  return [...CHATGPT_MODELS, ...DEVIN_MODELS, ...providers.flatMap(modelsOfProvider)].map((m) => ({ ...m, fusionBackend: sourceOf(m.source)?.fusionBackend }));
}
let sessionCounter = 0;
let projectCounter = 0;
let switchCounter = 0;

const index = (list: Session[]) => Object.fromEntries(list.map((s) => [s.id, s]));

const HISTORY = (title: string): Turn[] => [
  {
    id: `h-${title}`,
    status: "done",
    seconds: 18,
    steps: 3,
    prompts: [],
    blocks: [
      { kind: "user", id: `hu-${title}`, text: title },
      { kind: "text", id: `hx-${title}`, markdown: "这是一个已保存的历史会话（演示数据）：打开时会恢复它，历史消息按保存的样子显示。" },
    ],
  },
];

export function mockData(): LiveData {
  return {
    projects: PROJECTS,
    sessions: index(SESSIONS),
    pinnedSessionIds: pinnedOrder(PROJECTS, index(SESSIONS)),
    archived: [],
    tabs: OPEN_TABS,
    currentId: "s-file-ops",
    pendingSelect: null,
    models: buildModels(API_PROVIDERS),
    defaults: { model: CHATGPT_MODELS[0].id, reasoning: CHATGPT_MODELS[0].defaultEffort, autonomy: "code", mode: "auto" },
    devin: DEVIN_ACCOUNT,
    chatgpt: CHATGPT_ACCOUNT,
    providers: API_PROVIDERS,
    maxOpen: 4,
    maxSteps: 80,
    reconnectInterval: DEFAULT_RECONNECT_INTERVAL,
    reconnectLimit: DEFAULT_RECONNECT_LIMIT,
    devinPath: "",
    hiddenModels: [],
    uiLanguage: "zh-CN",
    logFolder: "%APPDATA%\\WittyCode\\logs",
    themeChoice: "dark",
    fontScale: "md",
    followUp: "queue",
    sidebarWidth: 288,
    conversationWidth: 280,
    inspectorWidth: 0,
    memoryEnabled: true,
    memoryRecall: true,
    memoryCapture: true,
    memoryCurate: true,
    memoryEngines: memoryEngines(),
    compactAuto: true,
    compactAt: COMPACT_AT_DEFAULT,
    maskAuto: true,
    maskKeep: MASK_KEEP_DEFAULT,
    maskAt: MASK_AT_DEFAULT,
    fusionMain: "",
    fusionWorkers: [],
    fusionLights: [],
    fusionLight: "",
    fusionReasoning: {},
    fusionAffinities: {},
    fusionPreference: 50,
    fusionMaxSeconds: 900,
    fusionMaxSecondsAdaptive: true,
    fusionStepsMin: 16,
    fusionStepsMinAdaptive: true,
    fusionStepsMax: 32,
    fusionStepsMaxAdaptive: true,
    thinkChinese: true,
    answerLanguage: "auto",
    thinkingLanguage: "zh-CN",
    numberedReply: true,
    soundEnabled: true,
    soundQuestion: "C:\\Apps\\WittyCode\\desktop\\asset\\sound\\question.wav",
    soundComplete: "C:\\Apps\\WittyCode\\desktop\\asset\\sound\\complete.wav",
    soundError: "C:\\Apps\\WittyCode\\desktop\\asset\\sound\\error.wav",
    lastProject: "",
    memory: { latest: MOCK_MEMORY_LATEST, unseen: 2, seen: MOCK_MEMORY_LATEST - 2, pending: MOCK_PENDING },
    maximized: false,
    offline: false,
    agentPanel: null,
    agentTurns: [],
    filePanel: null,
    pathMenu: null,
  };
}


export function previewCommands({ setState: set, getState: get }: StoreApi<Store<File>>): PageCommands<File> {
  return {
    minimizeWindow: () => {
      void bridge.window.minimize();
      get().say("（演示）这里会把窗口最小化。");
    },
    toggleMaximize: async () => set({ maximized: await bridge.window.toggleMaximize() }),
    quit: () =>
      confirmQuit(get(), () => {
        void bridge.window.close();
        get().say("（演示）这里会关闭窗口。");
      }),

    openSaved: (id) => {
      const s = get().sessions[id];
      if (!s) return;
      if (get().tabs.includes(id)) return set({ currentId: id });
      get().patchSession(id, (x) => ({ ...x, mark: "opening", workingLabel: "正在连接…", turns: x.turns.length ? x.turns : HISTORY(x.title) }));
      set((st) => ({ tabs: [...st.tabs, id], currentId: id }));
      window.setTimeout(() => get().patchSession(id, (x) => ({ ...x, mark: "ready", workingLabel: "就绪" })), 700);
    },

    reorderSession: (projectId, id, targetId, after) => set((s) => {
      const source = s.sessions[id];
      const target = s.sessions[targetId];
      if (!source || !target || id === targetId || source.projectId !== projectId || !sameSessionPartition(source, target)) return s;
      if (source.pinned) return { pinnedSessionIds: moveBefore(s.pinnedSessionIds, id, targetId, after) };
      const project = s.projects.find((p) => p.id === projectId);
      if (!project?.sessionIds.includes(id) || !project.sessionIds.includes(targetId)) return s;
      return { projects: s.projects.map((p) => (p.id === projectId ? { ...p, sessionIds: moveBefore(p.sessionIds, id, targetId, after) } : p)) };
    }),

    reorderProject: (id, targetId, after) => set((s) => {
      if (id === targetId || !s.projects.some((p) => p.id === id) || !s.projects.some((p) => p.id === targetId)) return s;
      return { projects: orderProjects(s.projects, moveBefore(s.projects.map((p) => p.id), id, targetId, after)) };
    }),

    setSessionPinned: (projectId, id, pinned) => set((s) => {
      const row = s.sessions[id];
      const project = s.projects.find((p) => p.id === projectId);
      if (!row || row.projectId !== projectId || !project?.sessionIds.includes(id) || typeof pinned !== "boolean" || !!row.pinned === pinned) return s;
      return {
        sessions: { ...s.sessions, [id]: { ...row, pinned } },
        // a new pin goes to the top of the strip; unpinning puts the row back at the head of its project's ordinary rows
        pinnedSessionIds: pinned ? [id, ...s.pinnedSessionIds.filter((x) => x !== id)] : s.pinnedSessionIds.filter((x) => x !== id),
        projects: pinned ? s.projects : s.projects.map((p) => p !== project ? p : {
          ...p, sessionIds: frontOfPartition(p.sessionIds, id, false, (item) => !!s.sessions[item]?.pinned),
        }),
      };
    }),

    createSession: async (pid) => {
      const st = get();
      const id = `s-new-${++sessionCounter}`;
      const base = st.landing.settings ?? st.defaults;
      const settings = st.landing.fusion ? settingsForModel(st.models, base, st.fusionMain).settings : { ...base };
      const effort = fusionEffort(st.fusionReasoning, "main", st.fusionMain);
      if (st.landing.fusion && effort) settings.reasoning = effort;
      const m = findModel(st.models, settings.model);
      const session: Session = {
        id,
        projectId: pid,
        title: "新会话",
        fusion: !!st.landing.fusion,
        mark: "opening",
        modified: "刚刚",
        turns: [],
        usage: null,
        context: { used: null, model: settings.model, window: m?.window ?? 250_000 },
        settings,
        workingLabel: "正在连接…",
        draft: "",
        attachments: [],
      };
      set((s) => ({
        sessions: { ...s.sessions, [id]: session },
        projects: s.projects.map((p) => (p.id === pid ? { ...p, collapsed: false } : p)),
        tabs: [...s.tabs, id],
        currentId: id,
        lastProject: pid,
      }));
      window.setTimeout(() => get().patchSession(id, (x) => x.mark === "opening" ? { ...x, mark: "ready", workingLabel: "就绪" } : x), 600);
      return id;
    },

    archiveSession: (id) => {
      const s = get().sessions[id];
      if (!s || !get().projects.some((p) => p.id === s.projectId && p.sessionIds.includes(id))) return;
      if (s.mark === "running" || s.mark === "attention") return get().say("这个会话还在运行：先停止它，再归档。");
      if (s.mark) get().closeTab(id, true);
      const row: SavedRow = {
        id: s.id,
        projectId: s.projectId,
        title: s.title,
        modified: s.modified,
        modifiedAt: s.modifiedAt ?? Date.now(),
        engine: engineOfSession(get().models, s),
        pinned: !!s.pinned,
        settings: { ...s.settings, model: "" },
        usage: null,
        context: { used: null, window: 0, model: "", compacted: false },
        workingLabel: "",
      };
      set((st) => ({
        archived: [row, ...st.archived.filter((r) => r.id !== id)],
        pinnedSessionIds: st.pinnedSessionIds.filter((x) => x !== id),
        projects: st.projects.map((p) => ({ ...p, sessionIds: p.sessionIds.filter((x) => x !== id) })),
      }));
      get().say("已归档，可以在侧栏底部的「已归档」里找回。");
    },
    unarchiveSession: (id) => {
      const row = get().archived.find((r) => r.id === id);
      if (!row) return;
      set((st) => ({
        archived: st.archived.filter((r) => r.id !== id),
        pinnedSessionIds: row.pinned ? [id, ...st.pinnedSessionIds.filter((x) => x !== id)] : st.pinnedSessionIds,
        projects: st.projects.map((p) => p.id === row.projectId ? {
          ...p, sessionIds: frontOfPartition(p.sessionIds, id, !!row.pinned, (item) => !!st.sessions[item]?.pinned),
        } : p),
      }));
    },
    setSessionTitle: (id, title) => {
      const name = title.trim();
      if (!name) return get().say("（演示）留空会恢复引擎自己的标题。");
      get().patchSession(id, (x) => ({ ...x, title: name }));
    },

    closeTab: (id, force = false) => {
      const close = () => {
        cancelRun(id);
        set((st) => {
          const at = st.tabs.indexOf(id);
          const tabs = st.tabs.filter((t) => t !== id);
          const currentId = st.currentId === id ? (tabs[Math.min(at, tabs.length - 1)] ?? null) : st.currentId;
          const sessions = { ...st.sessions };
          if (st.projects.some((p) => p.sessionIds.includes(id))) {
            sessions[id] = { ...st.sessions[id]!, mark: undefined, draft: "", attachments: [] };
          } else {
            delete sessions[id]; // an unsent draft never became a saved row
          }
          return { tabs, currentId, sessions };
        });
      };
      if (!get().sessions[id]) return;
      if (force) close();
      else confirmClose(get(), id, close);
    },

    reconnect: (id) => {
      get().patchSession(id, (s) => ({
        ...s,
        mark: "opening",
        workingLabel: "正在连接…",
        turns: s.turns.map((t) => ({
          ...t,
          blocks: t.blocks.map((b) => (b.kind === "error" ? { ...b, resolved: true } : b)),
        })),
      }));
      window.setTimeout(() => get().patchSession(id, (s) => ({ ...s, mark: "ready", workingLabel: "就绪" })), 900);
    },

    unqueue: (id, queueId) => {
      get().patchSession(id, (s) => {
        let returned = "";
        const turns = s.turns.map((turn) => ({ ...turn, blocks: turn.blocks.filter((block) => {
          if (block.kind === "user" && block.id === queueId && block.pending && block.retractable) {
            returned = block.text;
            return false;
          }
          return true;
        }) }));
        return { ...s, turns, draft: returned ? [returned, s.draft].filter(Boolean).join("\n") : s.draft, queued: queueId ? s.queued?.filter((m) => m.id !== queueId) : undefined };
      });
    },
    editQueued: (id, queueId, text) => {
      get().patchSession(id, (s) => ({ ...s, queued: s.queued?.map((m) => (m.id === queueId ? { ...m, text: text.trim() } : m)) }));
    },
    sendQueued: (id, queueId) => {
      get().patchSession(id, (s) => ({ ...s, queued: s.queued?.filter((m) => m.id !== queueId) }));
      get().say("（演示）已交给正在运行的这一轮。");
    },
    openAgent: () => undefined, // ... and have no sub-agents
    closeAgent: () => set({ agentPanel: null, agentTurns: [] }),
    transferFusionExpert: () => get().say("（演示）已确认转交。"),
    resumeFusionExpert: () => get().say("（演示）已允许继续。"),
    authorizeFusionModel: () => get().say("（演示）已授权工作模型。"),
    changeFusionMain: () => get().say("（演示）已更换主模型。"),
    openFile: (ref, how = "panel") => {
      const sessionId = get().currentId;
      if (!sessionId) return;
      if (how !== "panel") return get().say(`（演示）${{ default: "用默认程序打开", choose: "选择打开方式", reveal: "在文件夹中显示" }[how]}：${ref}`);
      const name = ref.replace(/:\d+(-\d+)?$/, "").split(/[\\/]/).pop() ?? ref;
      const preview = /\.pdf$/i.test(name) ? "pdf" : /\.(png|jpe?g|gif|webp|svg)$/i.test(name) ? "image" : null;
      if (preview) {
        const pages = preview === "pdf" ? Array.from({ length: 4 }, () => ({ w: 595, h: 842 })) : [];
        const file: FileView = { kind: preview, pages, path: `C:\\Users\\me\\proj\\${name}`, name, dir: "C:\\Users\\me\\proj", text: "", size: 183_400, lines: 0, encoding: "", truncated: false, markdown: false, line: null, lineEnd: null };
        set({ agentPanel: null, agentTurns: [], filePanel: { sessionId, ref, status: "ready", file } });
        return;
      }
      const markdown = /\.md$/i.test(name);
      const text = markdown
        ? "# 示例文档\n\n这是设计页里的示例内容，真实窗口里是文件本身。\n\n- 第一项\n- 第二项，带一个 `docs/handoff.md` 路径\n\n| 列 | 值 |\n| --- | --- |\n| a | 1 |\n"
        : Array.from({ length: 40 }, (_, i) => `line ${i + 1}: ${"x".repeat((i * 7) % 30)}`).join("\n");
      const range = /:(\d+)(?:-(\d+))?$/.exec(ref);
      const line = Number(range?.[1]) || null;
      const lineEnd = Number(range?.[2]) || null;
      set({
        agentPanel: null,
        agentTurns: [],
        filePanel: {
          sessionId,
          ref,
          status: "ready",
          file: { kind: "text", pages: [], path: `C:\\Users\\me\\proj\\${name}`, name, dir: "C:\\Users\\me\\proj", text, size: text.length, lines: text.split("\n").length, encoding: "UTF-8", truncated: false, markdown, line, lineEnd },
        },
      });
    },
    refreshPlanUsage: () => undefined, // (the demo's figures are fixed)
    filePage: async (_ref, page) => {
      const label = `第 ${page + 1} 页（演示）`;
      const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="595" height="842"><rect width="595" height="842" fill="#fff"/><text x="40" y="80" font-size="28" fill="#333" font-family="sans-serif">${label}</text></svg>`;
      return `data:image/svg+xml;base64,${btoa(svg)}`;
    },
    inlineImage: async () => { throw new Error("演示中没有可预览的本地图片。"); },
    inlineVideoPoster: async () => { throw new Error("演示中没有可预览的本地视频。"); },
    fileVideo: async () => null,
    watchVideo: () => () => {},
    closeFile: () => set({ filePanel: null }),
    copyPath: (ref) => get().say(`（演示）已复制路径：${ref}`),
    showPathMenu: (ref, x, y) => set({ pathMenu: { ref, x, y } }),
    hidePathMenu: () => set({ pathMenu: null }),

    addProject: () => {
      const id = `p-new-${++projectCounter}`;
      set((s) => ({
        projects: [{ id, name: `my-project-${projectCounter}`, path: `D:\\Projects\\my-project-${projectCounter}`, collapsed: false, sessionIds: [] }, ...s.projects],
      }));
      get().say("已添加项目文件夹（演示）。");
    },

    removeProject: (id) =>
      confirmRemoveProject(get(), id, (open) => {
        open.forEach((sid) => get().closeTab(sid, true));
        set((s) => ({ projects: s.projects.filter((x) => x.id !== id), pinnedSessionIds: s.pinnedSessionIds.filter((x) => s.sessions[x]?.projectId !== id) }));
      }),

    refreshProjects: () => get().say("已刷新会话列表。"),
    revealProject: () => get().say("（演示）这里会在资源管理器中打开文件夹。"),

    attachFiles: async (id, files) => {
      const items = await readFiles(files, get().say);
      if (items.length) get().patchSession(id, (s) => ({ ...s, attachments: [...s.attachments, ...items] }));
    },
    pickAttachments: async () => get().say("（演示）这里会打开文件选择对话框。"),
    removeAttachment: (id, aid) => get().patchSession(id, (s) => ({ ...s, attachments: s.attachments.filter((a) => a.id !== aid) })),

    send: (id) => {
      const s = get().sessions[id];
      if (!s) return;
      if (s.mark !== "ready" && s.mark !== "opening") return get().say("（演示）运行中可以排队或引导，设计稿里没有做；真实应用里 Enter 排队、Ctrl+Enter 立即引导。");
      if (!s.draft.trim() && s.attachments.length === 0) return;
      runTurn(id);
    },

    stop: (id) => cancelRun(id, true),
    compact: async () => get().say("（演示）真实应用里这里会把更早的对话压缩成摘要。"),
    startGoal: async (_id, text) => get().say(`（演示）真实应用里模型会一轮轮朝「${text}」做下去。`),
    refreshSkills: () => set({ skills: DEMO_SKILLS }),

    choose: (field, value) => {
      const id = get().currentId;
      if (!id) return get().chooseLanding(field, value);
      const st = get();
      const session = st.sessions[id]!;
      if (field !== "model") {
        get().patchSession(id, (s) => ({ ...s, settings: { ...s.settings, [field]: value } }));
        return;
      }
      if (value === "fusion") return get().say("（演示）真实应用中可在会话空闲时切换 Fusion，并保留历史和专家上下文。");
      const model = findModel(st.models, value);
      if (!model) return;
      if (session.fusion) get().patchSession(id, (s) => ({ ...s, fusion: false }));
      const was = findModel(st.models, session.settings.model);
      if (engineOfSource(model.source) !== engineOfSession(st.models, session)) return switchEngine(get(), id, model, was);
      const { settings, changed } = settingsForModel(st.models, session.settings, value);
      get().patchSession(id, (s) => ({ ...s, settings, context: { ...s.context, model: value, window: model.window } }));
      if (changed.includes("reasoning")) {
        get().say(
          model.efforts.length === 0
            ? `${model.label} 没有推理档位，推理设置已停用。`
            : `${model.label} 不支持「${effortLabel(session.settings.reasoning)}」推理，已改为「${effortLabel(settings.reasoning)}」。`,
        );
      }
    },

    answerPermission: (sessionId, promptId, value) => settlePrompt(sessionId, promptId, value),
    approvePlan: async (id, planId) => {
      if (get().sessions[id]?.pendingPlan?.id !== planId) return;
      get().patchSession(id, (session) => ({ ...session, pendingPlan: null, settings: { ...session.settings, mode: "auto" } }));
      get().say("（演示）已批准计划。");
    },
    answerQuestion: (sessionId, promptId, answers) => {
      const joined = (a: QuestionAnswer | undefined) => (Array.isArray(a) ? a.join("、") : (a ?? ""));
      const turn = get().sessions[sessionId]?.turns.find((t) => t.prompts.some((p) => p.id === promptId));
      const prompt = turn?.prompts.find((p) => p.id === promptId);
      if (turn && prompt?.kind === "question") {
        const pairs = prompt.questions.map((q, i): [string, string] => [q.question, joined(answers?.[i])]);
        get().patchTurn(sessionId, turn.id, (t) => ({
          ...t,
          blocks: [...t.blocks, { kind: "qa", id: `qa-${promptId}`, pairs: answers ? pairs : [], cancelled: !answers }],
        }));
      }
      settlePrompt(sessionId, promptId, answers ? answers.map(joined).join("；") : "cancel");
    },

    setUiLanguage: (uiLanguage) => set({ uiLanguage }),
    setTheme: (themeChoice) => set({ themeChoice }),
    setFontScale: (fontScale) => set({ fontScale }),
    setFollowUp: (followUp) => set({ followUp }),
    saveProvider: async (draft) => {
      try {
        const saved = await bridge.providers.save(draft);
        set((s) => {
          const exists = s.providers.some((p) => p.id === saved.id);
          const providers = exists ? s.providers.map((p) => (p.id === saved.id ? saved : p)) : [...s.providers, saved];
          return { providers, models: buildModels(providers) };
        });
        get().say(`已保存「${saved.name}」：${saved.models.length} 个模型现在可以在模型菜单里选。`);
        return true;
      } catch (e) {
        get().say(`没有保存成功：${e instanceof Error ? e.message : String(e)}`);
        return false;
      }
    },

    removeProvider: (id) =>
      confirmDeleteProvider(get(), id, async (p) => {
        await bridge.providers.remove(id);
        set((s) => {
          const providers = s.providers.filter((x) => x.id !== id);
          const defaults = s.defaults.model.startsWith(`api:${id}:`) ? { model: "claude-haiku-5-5", reasoning: "low", autonomy: "off", mode: s.defaults.mode } : s.defaults;
          return { providers, models: buildModels(providers), defaults, providerEdit: null };
        });
        get().say(`已删除「${p.name}」。`);
      }),

    testProvider: async (id) => {
      const p = get().providers.find((x) => x.id === id);
      if (!p) return;
      set((s) => ({ providers: s.providers.map((x) => (x.id === id ? { ...x, status: { ok: true, text: "正在测试…" } } : x)) }));
      const r = await bridge.providers.test(p);
      set((s) => ({ providers: s.providers.map((x) => (x.id === id ? { ...x, status: { ok: r.ok, text: r.text } } : x)) }));
    },

    devinLogin: async () => {
      set((s) => ({ devin: { ...s.devin, auth: "signing-in" } }));
      const devin = await bridge.devin.login();
      set({ devin });
      if (devin.auth === "signed-in") get().say(`已登录 Devin${devin.email ? `：${devin.email}` : ""}${devin.plan ? `（${devin.plan}）` : ""}。`);
    },
    devinCancel: async () => set({ devin: await bridge.devin.cancelLogin() }),
    devinLogout: async () => {
      set({ devin: await bridge.devin.logout() });
      get().say("已退出 Devin（Devin 桌面版和命令行共用这个登录，它们也会退出）。打开着的 Devin 会话在下次发送时会提示重新登录。");
    },
    devinEnable: async (on) => set({ devin: await bridge.devin.setEnabled(on) }),
    chatgptLogin: async (options) => {
      set((s) => ({ chatgpt: { ...s.chatgpt, auth: "signing-in", signingIn: true } }));
      const chatgpt = await bridge.chatgpt.login(options);
      set({ chatgpt });
      if (chatgpt.auth === "signed-in") get().say(chatgpt.planEnabled ? `已登录 ChatGPT：${chatgpt.email}。` : "已登录 ChatGPT，但没有允许使用套餐。");
    },
    chatgptCancel: async () => set({ chatgpt: await bridge.chatgpt.cancelLogin() }),
    chatgptLogout: async (clientId) => {
      set({ chatgpt: await bridge.chatgpt.logout(clientId) });
      get().say("已退出 ChatGPT。打开着的 ChatGPT Plan 会话在下次发送时会提示重新登录。");
    },
    chatgptUse: async (clientId) => set({ chatgpt: await bridge.chatgpt.use(clientId) }),
    chatgptEnable: async (on) => set({ chatgpt: await bridge.chatgpt.setEnabled(on) }),
    chatgptWelcome: async () => set({ chatgpt: await bridge.chatgpt.welcomed() }),
    recheckDevin: async () => get().say("已重新检测：仍然没有找到 devin。"),

    setDefault: (field, value) =>
      set((s) => {
        if (field !== "model") return { defaults: { ...s.defaults, [field]: value } };
        return { defaults: settingsForModel(s.models, s.defaults, value).settings };
      }),
    setModelsVisible: (ids, visible) =>
      set((s) => ({ hiddenModels: visible ? s.hiddenModels.filter((id) => !ids.includes(id)) : [...s.hiddenModels, ...ids.filter((id, i) => !s.hiddenModels.includes(id) && ids.indexOf(id) === i)] })),
    setMaxOpen: (maxOpen) => set({ maxOpen: Math.max(1, Math.min(16, maxOpen)) }),
    setMaxSteps: (maxSteps) => set({ maxSteps }),
    setReconnectInterval: (reconnectInterval) => set({ reconnectInterval }),
    setReconnectLimit: (reconnectLimit) => set({ reconnectLimit }),
    setMemoryEnabled: (memoryEnabled) => set({ memoryEnabled }),
    setMemoryRecall: (memoryRecall) => set({ memoryRecall }),
    setMemoryCapture: (memoryCapture) => set({ memoryCapture }),
    setMemoryCurate: (memoryCurate) => set({ memoryCurate }),
    setMemoryEngines: (memoryEngines) => set({ memoryEngines }),
    setCompactAuto: (compactAuto) => set({ compactAuto }),
    setFusionSetting: (key, value) => {
      if (key === "fusionMaxSeconds") {
        if (typeof value === "number") return set({ fusionMaxSeconds: value, fusionMaxSecondsAdaptive: false });
        if (typeof value === "object" && !Array.isArray(value) && typeof value.seconds === "number" && typeof value.adaptive === "boolean") {
          set({ fusionMaxSeconds: value.seconds, fusionMaxSecondsAdaptive: value.adaptive });
        }
        return;
      }
      if (key === "fusionLights" && Array.isArray(value)) return set({ fusionLights: value, fusionLight: value[0] ?? "" });
      if (key === "fusionLight" && typeof value === "string") return set({ fusionLight: value, fusionLights: value ? [value] : [] });
      if (key !== "fusionSteps") return set({ [key]: value } as Partial<LiveData>);
      if (typeof value !== "object" || Array.isArray(value)) return;
      const { min, minAdaptive, max, maxAdaptive } = value;
      if (typeof min === "number" && typeof max === "number" && typeof minAdaptive === "boolean" && typeof maxAdaptive === "boolean") {
        set({ fusionStepsMin: min, fusionStepsMinAdaptive: minAdaptive, fusionStepsMax: max, fusionStepsMaxAdaptive: maxAdaptive });
      }
    },
    setThinkChinese: (thinkChinese) => set({ thinkChinese, thinkingLanguage: thinkChinese ? "zh-CN" : "auto" }),
    setLanguage: (key, value) => set({ [key]: value, ...(key === "thinkingLanguage" ? { thinkChinese: value === "zh-CN" } : {}) }),
    setSoundEnabled: (soundEnabled) => set({ soundEnabled }),
    setSoundPath: (key, path) => set({ [key]: path || mockData()[key] }),
    pickSound: () => get().say("演示界面不选择本机声音文件。"),
    previewSound: () => get().say("演示界面不播放声音。"),
    setCompactAt: (percent) => set({ compactAt: clampCompactAt(percent) }),
    setMaskAuto: (maskAuto) => set({ maskAuto }),
    setMaskKeep: (turns) => set({ maskKeep: clampMaskKeep(turns) }),
    setMaskAt: (percent) => set({ maskAt: clampMaskAt(percent) }),
    setDevinPath: (devinPath) => set({ devinPath }),
    setSidebarWidth: (sidebarWidth) => set({ sidebarWidth }),
    setConversationWidth: (conversationWidth) => set({ conversationWidth }),
    setInspectorWidth: (inspectorWidth) => set({ inspectorWidth }),
    openLightbox: (lightbox) => set({ lightbox }),

  };
}

/** The conversation moves to the other engine's model. Neither engine can read the other's context, so the other side
 *  starts a fresh native session and the next message carries the earlier conversation's text (`lib/handoff.ts`). In
 *  the real app Python does this; here the page only shows what would happen. */
function switchEngine(st: Store<File>, id: string, model: ModelChoice, was: ModelChoice | undefined) {
  const session = st.sessions[id]!;
  if (session.mark === "running" || session.mark === "attention") return st.say("本轮还在运行：结束后才能换引擎。");
  const engine = engineOfSource(model.source);
  const { settings, changed } = settingsForModel(st.models, session.settings, model.id);
  const h = handoffOf(session.turns);
  const block: SwitchBlock = {
    kind: "switch",
    id: `sw-${++switchCounter}`,
    from: { model: was?.label ?? session.settings.model, engine: runtimeEngineLabel(engineOfSession(st.models, session)) },
    to: { model: model.label, engine: runtimeEngineLabel(engine) },
    carried: h.carried,
    total: h.total,
    bytes: h.bytes,
    truncated: h.truncated,
  };
  st.patchSession(id, (s) => ({
    ...s,
    settings,
    engine,
    // Tokens add up over the whole conversation, whatever engine used them; the context window is the new model's own.
    context: { used: null, model: model.id, window: model.window },
    handoff: h.carried > 0 ? { carried: h.carried, truncated: h.truncated, to: model.label } : undefined,
    turns: h.total > 0 ? [...s.turns, { id: `turn-sw-${switchCounter}`, blocks: [block], prompts: [], status: "done" }] : s.turns,
  }));
  const level = permissionsFor(engine).find((l) => l.value === settings.autonomy)?.label;
  st.say(
    `已换到 ${model.label}（${runtimeEngineLabel(engine)}）。${h.carried > 0 ? `之前 ${h.carried} 条对话的文字会随下一条消息交给它。` : ""}${changed.includes("autonomy") ? `权限回到「${level}」。` : ""}`,
  );
}
