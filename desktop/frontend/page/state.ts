import type { AttachmentView, Engine, MemoryState, ProviderDraft, Session, SessionSettings, SkillItem, Turn } from "../types";
import type { FollowUp, FusionSettingKey, HandoffChoice, InlineImageInfo, QuestionAnswer, SettingValue, SoundKey, SoundKind, VideoCommand, VideoOpen, VideoUpdate } from "../protocol";
import type { LiveData } from "./reducer";

export interface DialogSpec {
  title: string;
  body: string;
  confirmLabel: string;
  danger?: boolean;
  onConfirm: () => void;
  /** the attachments of a conversation that changes engine: a list to tick, one by one. Nothing is ticked at first and
   *  Enter does not confirm: what goes along is the user's choice alone. `onPick` gets the ids ticked (maybe none). */
  carry?: { choice: HandoffChoice; onPick: (ids: string[], overLimit: boolean) => void };
  /** Enter does not confirm: a question the user must answer on purpose (Enter is also what sent the message) */
  noEnter?: boolean;
  /** a line of text to fill in (Enter or the button hands it to `onSubmit`); `onConfirm` is not used */
  input?: { value: string; placeholder?: string; onSubmit: (value: string) => void };
}

/** The first message box, shown while no conversation is open. Nothing exists in Python until a message is sent from it. */
export interface Landing {
  draft: string;
  /** the project chosen for the new conversation; null: the last one used, else the first */
  projectId: string | null;
  /** the conversation is being opened for the message just sent */
  starting: boolean;
  /** This unsent conversation only; never written back to the saved defaults. */
  settings?: SessionSettings;
  /** An explicit choice for this new conversation only. */
  fusion?: boolean;
  /** The first message starts a goal (as `/goal` would) instead of an ordinary message. */
  goal?: boolean;
}

/** Every desktop command has a design counterpart. Neither mode installs the other as a fallback. */
export interface PageCommands<AttachmentFile> {
  // ---- actions
  minimizeWindow: () => void;
  toggleMaximize: () => Promise<void>;
  /** closing the window: asks first when a session is still working */
  quit: () => void;
  openSaved: (id: string) => void;
  /** move a sidebar row within its partition — the pinned strip is one partition across projects,
   *  ordinary rows stay inside their project; `projectId` is the dragged row's own project */
  reorderSession: (projectId: string, id: string, targetId: string, after: boolean) => void;
  /** move a project next to another one in the sidebar; the live backend persists the order */
  reorderProject: (id: string, targetId: string, after: boolean) => void;
  setSessionPinned: (projectId: string, id: string, pinned: boolean) => void;
  /** open a conversation in `projectId`; its id, or null when it could not be opened (the user was told why) */
  createSession: (projectId: string) => Promise<string | null>;
  /** hide a conversation (open ones are closed first) / bring it back / name it here */
  archiveSession: (id: string) => void;
  unarchiveSession: (id: string) => void;
  /** the name shown here for the conversation; "" gives the engine's own title back */
  setSessionTitle: (id: string, title: string) => void;
  closeTab: (id: string, force?: boolean) => void;
  reconnect: (id: string) => void;
  /** take a queued message back into the composer (with no `queueId`: all of them) */
  unqueue: (id: string, queueId?: string) => void;
  /** change the words of a waiting message (it keeps its place) / give a waiting message to the running turn now */
  editQueued: (id: string, queueId: string, text: string) => void;
  sendQueued: (id: string, queueId: string) => void;
  /** open a sub-agent's run in the side panel / close the panel */
  openAgent: (sessionId: string, agentId: string) => void;
  closeAgent: () => void;
  transferFusionExpert: (sessionId: string, agentId: string, model: string, role: "worker" | "light") => void;
  resumeFusionExpert: (sessionId: string, agentId: string) => void;
  updateFusionBudget: (sessionId: string, maxCalls: number, maxTokens: number, acceptUnknown: boolean) => void;
  authorizeFusionModel: (sessionId: string, model: string) => void;
  changeFusionMain: (sessionId: string, model: string) => void;
  /** open a file the conversation named (`ref` as the model wrote it): in the side panel, or outside the window with the
   *  default program / the system's "open with" / its folder */
  openFile: (ref: string, how?: "panel" | "default" | "choose" | "reveal") => void;
  /** read the ChatGPT account again (what the ChatGPT Plan badge shows); at most once in a while */
  refreshPlanUsage: () => void;
  /** Preview data as a `data:` URI; null on failure unless the caller wants the bridge's error. */
  filePage: (ref: string, page: number, width: number, reportError?: boolean) => Promise<string | null>;
  inlineImage: (sessionId: string, path: string) => Promise<InlineImageInfo>;
  inlineVideoPoster: (sessionId: string, path: string, width: number) => Promise<VideoOpen>;
  fileVideo: (command: VideoCommand) => Promise<VideoOpen | null>;
  watchVideo: (token: string, receive: (event: VideoUpdate) => void) => () => void;
  closeFile: () => void;
  copyPath: (ref: string) => void;
  /** the menu of a path (right click) */
  showPathMenu: (ref: string, x: number, y: number) => void;
  hidePathMenu: () => void;
  addProject: () => void;
  removeProject: (id: string) => void;
  /** reload the saved sessions of one project, or of all of them */
  refreshProjects: (id?: string) => void;
  /** show the project folder in Explorer */
  revealProject: (id: string) => void;
  /** dropped or pasted files become attachments of the session's next message */
  attachFiles: (id: string, files: AttachmentFile[]) => Promise<void>;
  /** the paperclip in the live app: Windows' own file dialog */
  pickAttachments: (id: string) => Promise<void>;
  removeAttachment: (id: string, attachmentId: string) => void;
  /** `how`, while a turn runs: `queue` holds the message until the turn is over, `steer` gives it to the running turn now */
  send: (id: string, how?: FollowUp) => void;
  stop: (id: string) => void;
  /** `/compact`: summarise the conversation now (the own loop does; Devin manages its own context) */
  compact: (id: string) => Promise<void>;
  /** `/goal`: a goal the model goes on with, round after round, until it is done or needs the user (any engine) */
  startGoal: (id: string, text: string) => Promise<void>;
  /** read the skills and custom commands again, for the project of a conversation (or the first message box's) */
  refreshSkills: (id?: string) => void;
  choose: (field: keyof SessionSettings, value: string) => void;
  answerPermission: (sessionId: string, promptId: string, value: string) => void;
  approvePlan: (sessionId: string, planId: string) => Promise<void>;
  /** answers: one per question (the chosen options of a multi-select one), or null when the user skips the questions */
  answerQuestion: (sessionId: string, promptId: string, answers: QuestionAnswer[] | null) => void;
  setTheme: (t: LiveData["themeChoice"]) => void;
  setFontScale: (f: LiveData["fontScale"]) => void;
  setFollowUp: (f: FollowUp) => void;
  saveProvider: (draft: ProviderDraft) => Promise<boolean>;
  removeProvider: (id: string) => void;
  testProvider: (id: string) => Promise<void>;
  devinLogin: () => Promise<void>;
  devinCancel: () => Promise<void>;
  devinLogout: () => Promise<void>;
  devinEnable: (on: boolean) => Promise<void>;
  /** "Continue with ChatGPT": the browser opens; resolves when the user has finished there. `add`: another account;
   *  `forceConsent`: ask again for the permission to use the plan */
  chatgptLogin: (options?: { add?: boolean; forceConsent?: boolean }) => Promise<void>;
  chatgptCancel: () => Promise<void>;
  chatgptLogout: (clientId?: string) => Promise<void>;
  chatgptUse: (clientId: string) => Promise<void>;
  chatgptEnable: (on: boolean) => Promise<void>;
  /** the user dismissed "You're using your ChatGPT plan" */
  chatgptWelcome: () => Promise<void>;
  /** ask Devin again whether it is there and signed in */
  recheckDevin: () => Promise<void>;
  setDefault: (field: keyof SessionSettings, value: string) => void;
  /** show or hide models in the conversation's model menu (the settings page's lists) */
  setModelsVisible: (ids: string[], visible: boolean) => void;
  setMaxOpen: (n: number) => void;
  setMaxSteps: (n: number) => void;
  setReconnectInterval: (n: number) => void;
  setReconnectLimit: (n: number) => void;
  /** the shared memory: the master switch, the engines that get it, and the state the memory page last heard of */
  setMemoryEnabled: (on: boolean) => void;
  setMemoryRecall: (on: boolean) => void;
  setMemoryCapture: (on: boolean) => void;
  setMemoryCurate: (on: boolean) => void;
  setMemoryEngines: (engines: Engine[]) => void;
  /** ChatGPT Plan: summarise a long conversation before it outgrows the model's window (switch), at this percent of it (50 to 95) */
  setCompactAuto: (on: boolean) => void;
  setCompactAt: (percent: number) => void;
  setMaskAuto: (on: boolean) => void;
  setMaskKeep: (turns: number) => void;
  setMaskAt: (percent: number) => void;
  setFusionSetting: (key: FusionSettingKey, value: SettingValue) => void;
  /** ask every model to write its thinking in Chinese */
  setThinkChinese: (on: boolean) => void;
  setLanguage: (key: "answerLanguage" | "thinkingLanguage", value: LiveData["answerLanguage"]) => void;
  setSoundEnabled: (on: boolean) => void;
  setSoundPath: (key: SoundKey, path: string) => void;
  pickSound: (kind: SoundKind) => void;
  previewSound: (kind: SoundKind) => void;
  setDevinPath: (p: string) => void;
  /** while the splitter is dragged; `commit` once it is let go (the live app then saves it) */
  setSidebarWidth: (px: number, commit?: boolean) => void;
  setConversationWidth: (px: number, commit?: boolean) => void;
  setInspectorWidth: (px: number) => void;
  openLightbox: (a: AttachmentView | null) => void;
}

export interface Store<AttachmentFile> extends LiveData, PageCommands<AttachmentFile> {
  // ---- what only the page knows
  /** live app: app.init has answered (until then only the title bar is drawn); the mock is ready at once */
  ready: boolean;
  /** live app: why it could not connect to Python */
  bootError: string | null;
  /** The desktop pipe closed; keep visible state without sending more commands. */
  backendDisconnected: string | null;
  settingsPage: string | null; // which page of the settings dialog is open; null: closed
  settingsDirty: boolean;
  setSettingsDirty: (dirty: boolean) => void;
  settingsSaving: boolean;
  setSettingsSaving: (saving: boolean) => void;
  providerEdit: string | null; // the provider being edited in the settings: its id, "new", or null
  sidebarOpen: boolean;
  openGroups: Record<string, boolean>;
  openItems: Record<string, boolean>;
  dialog: DialogSpec | null;
  lightbox: AttachmentView | null;
  notice: { id: number; text: string } | null;
  reviewOpen: boolean;
  dragging: boolean;
  landing: Landing;
  /** the skills and custom commands the command menu adds to its own (`skills.list`) */
  skills: SkillItem[];

  select: (id: string | null) => void;
  /** show the first message box (in `projectId` when given); the conversation itself is made when the first message goes */
  newSession: (projectId?: string) => void;
  setLandingDraft: (draft: string) => void;
  setLandingProject: (projectId: string | null) => void;
  setLandingFusion: (enabled: boolean) => void;
  /** send the first message box: the conversation is opened for it, then the message goes */
  startSession: () => Promise<void>;
  /** A blank conversation whose first message is a goal: the new session starts it like `/goal` would. */
  startLandingGoal: (text: string) => Promise<void>;
  setLandingGoal: (goal: boolean) => void;
  /** the first message box needs a conversation to put files in: open it now, with what is typed so far */
  adoptLanding: () => Promise<string | null>;
  /** ask for a new name (a line of text), then `setSessionTitle` */
  renameSession: (id: string) => void;
  toggleProject: (id: string) => void;
  setDraft: (id: string, draft: string) => void;
  askAboutChatText: (id: string, text: string) => void;
  chooseLanding: (field: keyof SessionSettings, value: string) => void;

  toggleGroup: (key: string) => void;
  toggleItem: (key: string) => void;
  openSettings: (page: string | null, providerEdit?: string | null) => void;
  setProviderEdit: (id: string | null) => void;
  setMemoryState: (state: MemoryState) => void;
  setSidebarOpen: (open: boolean) => void;
  setReviewOpen: (open: boolean) => void;
  setDragging: (v: boolean) => void;
  openDialog: (d: DialogSpec | null) => void;
  say: (text: string) => void;
  patchSession: (id: string, fn: (s: Session) => Session) => void;
  patchTurn: (sessionId: string, turnId: string, fn: (t: Turn) => Turn) => void;
}
