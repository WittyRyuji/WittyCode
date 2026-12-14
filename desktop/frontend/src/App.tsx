import { t } from "./lib/locale";
import { useEffect, useMemo, useRef, useState } from "react";
import { ListTodo, UsersRound } from "lucide-react";
import { currentSession, useStore } from "./store";
import { latestPlan } from "./lib/plan";
import { Sidebar } from "./components/Sidebar";
import { Tabs } from "./components/Tabs";
import type { ReadingPosition } from "../page/navigation";
import { Transcript } from "./components/Transcript";
import { AgentBar, AgentPanel } from "./components/Agents";
import { FilePanel, PathMenuHost } from "./components/FilePanel";
import { Composer } from "./components/Composer";
import { Message } from "./components/Message";
import { StatusBar } from "./components/StatusBar";
import { PlanPanel } from "./components/PlanPanel";
import { ConversationRail } from "./components/ConversationRail";
import { InspectorSplitter } from "./components/InspectorSplitter";
import { ChatGPTWelcome, DialogHost, DropOverlay, EmptyPage, LightboxHost } from "./components/Overlays";
import { ReviewBar, WIDTHS } from "./components/Review";
import { TitleBar } from "./components/TitleBar";
import { StyleGuide } from "./components/StyleGuide";
import { SettingsHost } from "./components/Settings";
import { applyUrlParams } from "./lib/params";
import { LIVE } from "./mode";

function useTheme() {
  const choice = useStore((s) => s.themeChoice);
  const scale = useStore((s) => s.fontScale);
  useEffect(() => {
    const root = document.documentElement;
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const apply = () => root.setAttribute("data-theme", choice === "system" ? (media.matches ? "dark" : "light") : choice);
    apply();
    media.addEventListener("change", apply);
    return () => media.removeEventListener("change", apply);
  }, [choice]);
  useEffect(() => {
    document.documentElement.setAttribute("data-fs", scale);
  }, [scale]);
}

function Main() {
  const session = useStore(currentSession);
  const tabs = useStore((s) => s.tabs);
  const readingPositions = useRef(new Map<string, ReadingPosition>());
  useEffect(() => {
    for (const id of readingPositions.current.keys()) if (!tabs.includes(id)) readingPositions.current.delete(id);
  }, [tabs]);
  const inspectorOpen = useStore((s) => (s.agentPanel !== null && s.agentPanel.sessionId === s.currentId) || (s.filePanel !== null && s.filePanel.sessionId === s.currentId));
  const setDragging = useStore((s) => s.setDragging);
  const say = useStore((s) => s.say);
  const attachFiles = useStore((s) => s.attachFiles);
  const depth = useRef(0);
  const olderPlan = session?.turnHistory?.olderPlan;
  const plan = useMemo(() => latestPlan(session?.turns ?? [], olderPlan), [session?.turns, olderPlan]);
  const [closedPlans, setClosedPlans] = useState<Set<string>>(() => new Set());
  const planOpen = !!session && !!plan && !inspectorOpen && !closedPlans.has(session.id);
  const [closedTeams, setClosedTeams] = useState<Set<string>>(() => new Set());
  const agents = session?.agents ?? [];
  const teamOpen = !!session && agents.length > 0 && !inspectorOpen && !closedTeams.has(session.id);
  const setTeamOpen = (open: boolean) => {
    if (!session) return;
    setClosedTeams((previous) => {
      const next = new Set(previous);
      if (open) next.delete(session.id);
      else next.add(session.id);
      return next;
    });
  };
  const setPlanOpen = (open: boolean) => {
    if (!session) return;
    setClosedPlans((previous) => {
      const next = new Set(previous);
      if (open) next.delete(session.id);
      else next.add(session.id);
      return next;
    });
  };

  const hasFiles = (e: React.DragEvent) => [...e.dataTransfer.types].includes("Files");
  return (
    <main
      className="main"
      onDragEnter={(e) => {
        if (!hasFiles(e)) return;
        depth.current++;
        setDragging(true);
      }}
      onDragOver={(e) => {
        if (!hasFiles(e)) return;
        e.preventDefault();
        e.dataTransfer.dropEffect = "copy";
      }}
      onDragLeave={(e) => {
        if (!hasFiles(e)) return;
        depth.current = Math.max(0, depth.current - 1);
        if (depth.current === 0) setDragging(false);
      }}
      onDrop={(e) => {
        if (!hasFiles(e)) return;
        e.preventDefault();
        depth.current = 0;
        setDragging(false);
        const sess = currentSession(useStore.getState());
        const files = [...e.dataTransfer.files];
        if (!sess) {
          // the first message box: the files need a conversation, which is opened now
          void useStore.getState().adoptLanding().then((id) => void (id && attachFiles(id, files)));
          return;
        }
        if (!(sess.mark === "ready" || sess.mark === "running" || sess.mark === "attention")) return say(t("composer.no_attachments"));
        void attachFiles(sess.id, files);
      }}
    >
      <Tabs>
        {plan && !inspectorOpen && (
          <button type="button" className={`plan-toggle${planOpen ? " open" : ""}`} aria-label={planOpen ? t("plan.close") : t("plan.open")} aria-expanded={planOpen} aria-controls={planOpen ? "conversation-plan" : undefined} onClick={() => setPlanOpen(!planOpen)}>
            <ListTodo size={16} aria-hidden />
            <span>{t("plan.title")}</span>
            <span className="num">{plan.completed}/{plan.steps.length}</span>
          </button>
        )}
        {agents.length > 0 && !inspectorOpen && (
          <button type="button" className={`plan-toggle agents-toggle${teamOpen ? " open" : ""}`} aria-label={teamOpen ? t("team.close") : t("team.open")} aria-expanded={teamOpen} aria-controls={teamOpen ? "conversation-team" : undefined} onClick={() => setTeamOpen(!teamOpen)}>
            <UsersRound size={16} aria-hidden />
            <span>{t("team.agents")}</span>
            <span className="num">{agents.filter((agent) => !agent.unstartedTransfer).length}</span>
          </button>
        )}
      </Tabs>
      <div className="conversation-body">
        <div className="conversation-column">
          {/* keyed: Python numbers turns and blocks per conversation, so two conversations share ids */}
          {session ? <Transcript key={session.id} session={session} positions={readingPositions.current} /> : <EmptyPage />}
          <Composer />
        </div>
        {(planOpen || teamOpen) && <ConversationRail>
          {planOpen && plan && <PlanPanel key={`plan:${session.id}`} plan={plan} onClose={() => setPlanOpen(false)} />}
          {teamOpen && <div id="conversation-team"><AgentBar session={session} onClose={() => setTeamOpen(false)} /></div>}
        </ConversationRail>}
      </div>
      <DropOverlay />
    </main>
  );
}

/** The shortcuts the app menu lists that only the real window has (in a browser they belong to the browser). */
function liveShortcut(e: KeyboardEvent): boolean {
  const st = useStore.getState();
  if (e.key === "F5" && !(e.ctrlKey || e.metaKey || e.altKey)) {
    e.preventDefault();
    st.refreshProjects();
    return true;
  }
  if (!(e.ctrlKey || e.metaKey) || e.altKey) return false;
  const editing = e.target instanceof HTMLElement && (e.target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName));
  switch (e.key.toLowerCase()) {
    case "w":
      e.preventDefault();
      if (st.currentId) st.closeTab(st.currentId);
      return true;
    case "o":
      e.preventDefault();
      st.addProject();
      return true;
    case "l":
      e.preventDefault();
      window.dispatchEvent(new Event("wc:focus-composer"));
      return true;
    case "q":
      e.preventDefault();
      st.quit();
      return true;
    case "end":
      // In the message box Ctrl+End still moves the caret to the end as well.
      if (!editing) e.preventDefault();
      window.dispatchEvent(new Event("wc:scroll-end"));
      return true;
  }
  return false;
}

/** The live app until app.init has answered: only the title bar, so the window can already be moved and closed. */
function Boot() {
  const error = useStore((s) => s.bootError);
  return (
    <div className="boot" role="status">
      {error && <p><Message value={error} /></p>}
    </div>
  );
}

export default function App() {
  useTheme();
  useStore((s) => s.uiLanguage);
  const sidebarOpen = useStore((s) => s.sidebarOpen);
  const setSidebarOpen = useStore((s) => s.setSidebarOpen);
  const reviewOpen = useStore((s) => s.reviewOpen);
  const setReviewOpen = useStore((s) => s.setReviewOpen);
  const ready = useStore((s) => s.ready);
  const sideW = useStore((s) => s.sidebarWidth);
  const agentOpen = useStore((s) => (s.agentPanel !== null && s.agentPanel.sessionId === s.currentId) || (s.filePanel !== null && s.filePanel.sessionId === s.currentId));
  const [initial] = useState<{ width?: string; guide?: boolean }>(() => (LIVE ? {} : applyUrlParams()));
  const [width, setWidth] = useState(initial.width ?? "auto");
  const [guide, setGuide] = useState(!!initial.guide);
  const resizing = useRef(false);

  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (LIVE && (!useStore.getState().ready || liveShortcut(e))) return;
      if (!(e.ctrlKey || e.metaKey)) return;
      if (e.key.toLowerCase() === "b") {
        e.preventDefault();
        setSidebarOpen(!useStore.getState().sidebarOpen);
      } else if (e.key === ",") {
        e.preventDefault();
        useStore.getState().openSettings("appearance");
      } else if (e.key.toLowerCase() === "n") {
        e.preventDefault();
        useStore.getState().newSession();
      }
    };
    const move = (e: MouseEvent) => {
      if (!resizing.current) return;
      const left = document.querySelector(".winframe")?.getBoundingClientRect().left ?? 0;
      useStore.getState().setSidebarWidth(Math.max(220, Math.min(440, e.clientX - left)));
    };
    const up = () => {
      if (!resizing.current) return;
      resizing.current = false;
      document.body.classList.remove("resizing");
      const st = useStore.getState();
      st.setSidebarWidth(st.sidebarWidth, true);
    };
    document.addEventListener("keydown", key);
    window.addEventListener("mousemove", move);
    window.addEventListener("mouseup", up);
    return () => {
      document.removeEventListener("keydown", key);
      window.removeEventListener("mousemove", move);
      window.removeEventListener("mouseup", up);
    };
  }, [setSidebarOpen]);

  if (LIVE && !ready) {
    return (
      <div className="review-root">
        <div className="winwrap">
          <div className="winframe">
            <TitleBar menu={false} />
            <Boot />
          </div>
        </div>
      </div>
    );
  }

  const w = WIDTHS.find((x) => x.id === width)?.width ?? 0;
  return (
    <div className={`review-root${reviewOpen ? " reviewing" : ""}`}>
      {!LIVE &&
        (reviewOpen ? (
          <ReviewBar width={width} onWidth={setWidth} onGuide={() => setGuide(true)} />
        ) : (
          <button type="button" className="review-show" onClick={() => setReviewOpen(true)}>
            {t("plan.review_bar")}
          </button>
        ))}
      <div className="winwrap">
        <div className="winframe" style={reviewOpen && w ? { width: w } : undefined}>
          <TitleBar />
          {/* The sidebar never takes more than a third of a narrow window. */}
          <div
            className={`app${agentOpen ? " inspecting" : ""}`}
            style={{ "--side-w": `min(${sideW}px, 36%)`, "--sidebar-column": sidebarOpen ? "var(--side-w)" : "0" } as React.CSSProperties}
          >
            {sidebarOpen ? <Sidebar /> : <div />}
            {sidebarOpen && (
              <div
                className="splitter"
                style={{ left: "calc(var(--side-w) - 3px)" }}
                onMouseDown={() => {
                  resizing.current = true;
                  document.body.classList.add("resizing");
                }}
              />
            )}
            <Main />
            <AgentPanel />
            <FilePanel />
            {agentOpen && <InspectorSplitter />}
            <StatusBar />
          </div>
        </div>
      </div>
      <SettingsHost />
      <DialogHost />
      <ChatGPTWelcome />
      <LightboxHost />
      <PathMenuHost />
      {guide && <StyleGuide onClose={() => setGuide(false)} />}
    </div>
  );
}
