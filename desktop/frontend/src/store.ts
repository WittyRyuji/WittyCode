// Assemble one page store. Only the selected command implementation exists in that store.
import { create } from "zustand";
import type { Landing, Store } from "../page/state";
import type { Session } from "../types";
import { emptyLiveData, type LiveData } from "../page/reducer";
import { desktopPage } from "./live";
import { mockData, previewCommands } from "./mock/page";
import { LIVE, liveSeed } from "./mode";
import { appendChatQuestion } from "./lib/copyChat";
import { setLanguage, t } from "./lib/locale";
import { settingsForModel } from "./lib/sessionSettings";
export { settingsForModel };
export type { DialogSpec } from "../page/state";

/** The project the first message box starts a conversation in: the one chosen there, else the one used last, else the first. */
export function landingProjectId(s: Pick<LiveData, "projects" | "lastProject"> & { landing: Landing }): string | null {
  const known = (id: string | null | undefined) => (id && s.projects.some((p) => p.id === id) ? id : null);
  return known(s.landing.projectId) ?? known(s.lastProject) ?? s.projects[0]?.id ?? null;
}

/** The key of an activity group's or a tool row's open state. Python numbers blocks per conversation ("b3" exists in
 *  every one of them), so the key carries the conversation. */
export const openKey = (sessionId: string, id: string) => `${sessionId}/${id}`;

let noticeTimer: number | undefined;

function assemblePage() {
  let start: (() => void) | undefined;
  const useStore = create<Store<File>>((set, get, api) => {
    const desktop = LIVE ? desktopPage(api) : null;
    start = desktop?.start;
    const seed = liveSeed();
    return {
      ...(desktop ? emptyLiveData(seed.theme, seed.fontScale) : mockData()),
      ...(desktop ? desktop.commands : previewCommands(api)),
      ready: !LIVE,
      bootError: null,
      errorDetails: null,
      backendDisconnected: null,
      settingsPage: null,
      settingsDirty: false,
      setSettingsDirty: (settingsDirty) => set({ settingsDirty }),
      settingsSaving: false,
      setSettingsSaving: (settingsSaving) => set({ settingsSaving }),
      providerEdit: null,
      sidebarOpen: true,
      openGroups: {},
      openItems: {},
      dialog: null,
      lightbox: null,
      notice: null,
      reviewOpen: !LIVE,
      dragging: false,
      landing: { draft: "", projectId: null, starting: false },
      skills: [],

      select: (id) => set({ currentId: id, pendingSelect: null }),

      newSession: (projectId) => {
        // (from a conversation: its project is where the next one starts, as it always was)
        set((s) => ({ currentId: null, pendingSelect: null, landing: { ...s.landing, settings: undefined, fusion: false, projectId: projectId ?? s.sessions[s.currentId ?? ""]?.projectId ?? s.landing.projectId } }));
        window.dispatchEvent(new Event("wc:focus-composer"));
      },

      setLandingDraft: (draft) => set((s) => ({ landing: { ...s.landing, draft } })),
      setLandingProject: (projectId) => set((s) => ({ landing: { ...s.landing, projectId } })),
      setLandingFusion: (fusion) => set((s) => ({ landing: { ...s.landing, fusion } })),

      adoptLanding: async () => {
        const st = get();
        if (st.landing.starting) return null;
        const projectId = landingProjectId(st);
        if (!projectId) {
          st.say(t("live.need_project"));
          st.addProject();
          return null;
        }
        set((s) => ({ landing: { ...s.landing, starting: true } }));
        let id: string | null = null;
        try {
          id = await get().createSession(projectId);
        } finally {
          set((s) => ({ landing: { ...s.landing, starting: false } }));
        }
        if (!id) return null;
        if (!get().sessions[id]) {
          get().say(t("live.not_ready"));
          return null;
        }
        const draft = get().landing.draft;
        get().patchSession(id, (x) => ({ ...x, draft }));
        set({ landing: { draft: "", projectId: null, starting: false } });
        return id;
      },

      startSession: async () => {
        const st = get();
        if (!st.landing.draft.trim() || st.landing.starting) return;
        const id = await get().adoptLanding();
        if (id) get().send(id);
      },

      startLandingGoal: async (text) => {
        if (get().landing.starting) return;
        const id = await get().adoptLanding();
        if (!id) return;
        get().patchSession(id, (x) => ({ ...x, draft: "" })); // the text went out as the goal
        await get().startGoal(id, text);
      },

      renameSession: (id) => {
        const s = get().sessions[id] ?? get().archived.find((r) => r.id === id);
        if (!s) return;
        get().openDialog({
          title: t("dialog.rename"),
          body: t("dialog.rename_hint"),
          confirmLabel: t("common.save"),
          onConfirm: () => undefined,
          input: { value: s.title, placeholder: t("dialog.session_name"), onSubmit: (value) => get().setSessionTitle(id, value) },
        });
      },
      toggleProject: (id) => set((s) => ({ projects: s.projects.map((p) => (p.id === id ? { ...p, collapsed: !p.collapsed } : p)) })),

      setDraft: (id, draft) => get().patchSession(id, (s) => ({ ...s, draft })),
      askAboutChatText: (id, text) => {
        if (get().currentId !== id) return;
        get().patchSession(id, (s) => ({ ...s, draft: appendChatQuestion(s.draft, text) }));
        window.dispatchEvent(new CustomEvent("wc:focus-composer", { detail: { endFor: id } }));
      },
      toggleGroup: (key) => set((s) => ({ openGroups: { ...s.openGroups, [key]: !s.openGroups[key] } })),
      toggleItem: (key) => set((s) => ({ openItems: { ...s.openItems, [key]: !s.openItems[key] } })),
      openSettings: (settingsPage, providerEdit = null) => {
        if (settingsPage === get().settingsPage) return set({ providerEdit });
        if (get().settingsSaving) return get().say(t("dialog.saving"));
        const leave = () => set({ settingsPage, providerEdit, settingsDirty: false });
        if (get().settingsDirty && settingsPage !== get().settingsPage) {
          get().openDialog({ title: t("dialog.discard"), body: t("dialog.unsaved"), confirmLabel: t("dialog.discard_changes"), danger: true, onConfirm: leave });
        } else leave();
      },
      setProviderEdit: (providerEdit) => set({ providerEdit }),

      chooseLanding: (field, value) => set((s) => {
        const base = s.landing.settings ?? s.defaults;
        const settings = field === "model" ? settingsForModel(s.models, base, value).settings : { ...base, [field]: value };
        return { landing: { ...s.landing, settings } };
      }),
      setMemoryState: (memory) => set({ memory: { latest: memory.latest, unseen: memory.unseen, seen: memory.seen, pending: memory.pending ?? 0 } }),
      setSidebarOpen: (sidebarOpen) => set({ sidebarOpen }),
      setReviewOpen: (reviewOpen) => set({ reviewOpen }),
      setDragging: (dragging) => set({ dragging }),
      openDialog: (dialog) => set({ dialog }),
      say: (text) => {
        const id = Date.now();
        set({ notice: { id, text } });
        window.clearTimeout(noticeTimer);
        noticeTimer = window.setTimeout(() => set((s) => (s.notice?.id === id ? { notice: null } : {})), 6000);
      },

      patchSession: (id, fn) => set((st) => (st.sessions[id] ? { sessions: { ...st.sessions, [id]: fn(st.sessions[id]!) } } : {})),
      patchTurn: (sessionId, turnId, fn) =>
        get().patchSession(sessionId, (s) => ({ ...s, turns: s.turns.map((t) => (t.id === turnId ? fn(t) : t)) })),
    };
  });
  useStore.subscribe(({ uiLanguage }, previous) => {
    if (uiLanguage !== previous.uiLanguage) {
      setLanguage(uiLanguage);
      document.documentElement.lang = uiLanguage;
    }
  });
  return { useStore, startPage() { const first = start; start = undefined; first?.(); } };
}

export const { useStore, startPage } = assemblePage();
export const currentSession = (s: Store<File>): Session | null => (s.currentId ? (s.sessions[s.currentId] ?? null) : null);
