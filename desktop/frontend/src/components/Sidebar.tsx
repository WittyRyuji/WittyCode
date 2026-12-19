import { useEffect, useRef, useState } from "react";
import { Archive, ArchiveRestore, Brain, ChevronRight, ExternalLink, FolderPlus, MoreHorizontal, Pencil, Pin, PinOff, Plus, RefreshCw, Settings as Gear, SquarePen, Trash2, Copy, FolderOpen } from "lucide-react";
import { useStore } from "../store";
import type { Project, Session } from "../../types";
import { MARK_TEXT } from "../lib/format";
import { t } from "../lib/locale";
import { sessionSourceLabel } from "../lib/models";
import { pinnedOrder, sameSessionPartition } from "../../page/sessionOrder";
import { formatRelative } from "../lib/time";
import { Menu, StateDot, type Anchor, type MenuItem } from "./ui";
import "../styles/sidebar.css";

function midClip(path: string, max = 36) {
  if (path.length <= max) return path;
  const keep = max - 1;
  const head = Math.ceil(keep * 0.4);
  return `${path.slice(0, head)}…${path.slice(path.length - (keep - head))}`;
}

/** Draws the sidebar again every 30 s, so that "刚刚" becomes "1 分钟前" by itself. */
function useTick(every = 30_000) {
  const [, setTick] = useState(0);
  useEffect(() => {
    const timer = window.setInterval(() => setTick((n) => n + 1), every);
    return () => window.clearInterval(timer);
  }, [every]);
}

/** The id the engine itself knows (what the engine would take to resume the session). */
const nativeIdOf = (s: Session) => s.nativeId || (s.id.startsWith("cx:") || s.id.startsWith("dv:") ? s.id.slice(3) : s.id);

const SESSION_DRAG = "application/x-wittycode-session";
const PROJECT_DRAG = "application/x-wittycode-project";
/** The project being dragged right now (one drag at a time in the window). */
const projectDrag: { current: string | null } = { current: null };

function SessionRow({ session, current, onMenu, dragging, projectName }: { session: Session; current: boolean; onMenu: (s: Session, a: Anchor) => void; dragging: { current: string | null }; projectName?: string }) {
  const [drop, setDrop] = useState<"before" | "after" | null>(null);
  const reorder = useStore((s) => s.reorderSession);
  const select = useStore((s) => s.select);
  const openSaved = useStore((s) => s.openSaved);
  const models = useStore((s) => s.models);
  const providers = useStore((s) => s.providers);
  const open = !!session.mark;
  const from = sessionSourceLabel(session, models, providers);
  // Measured from this moment, not from the last tick: a row that has just arrived is never a tick behind.
  const when = session.modifiedAt ? formatRelative(session.modifiedAt, Date.now()) : session.modified;
  const sub = [projectName, open ? t(MARK_TEXT[session.mark!]) : "", when, from].filter(Boolean).join(" · ");
  const canDrop = (id: string | null) => !!id && id !== session.id && sameSessionPartition(useStore.getState().sessions[id], session);
  return (
    <div
      className={`srow${current ? " current" : ""}${open ? " open" : ""}${session.mark ? ` m-${session.mark}` : ""}${drop ? ` drop-${drop}` : ""}`}
      data-session-id={session.id}
      draggable
      title={session.pinned ? t("sidebar.reorder_pinned") : t("sidebar.reorder")}
      onDragStart={(e) => {
        dragging.current = session.id;
        e.dataTransfer.setData(SESSION_DRAG, session.id);
        e.dataTransfer.effectAllowed = "move";
      }}
      onDragEnd={() => { dragging.current = null; setDrop(null); }}
      onDragOver={(e) => {
        if (!canDrop(dragging.current) || !e.dataTransfer.types.includes(SESSION_DRAG)) {
          setDrop(null);
          return;
        }
        e.preventDefault();
        e.dataTransfer.dropEffect = "move";
        const r = e.currentTarget.getBoundingClientRect();
        setDrop(e.clientY > r.top + r.height / 2 ? "after" : "before");
      }}
      onDragLeave={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDrop(null);
      }}
      onDrop={(e) => {
        setDrop(null);
        const id = e.dataTransfer.getData(SESSION_DRAG);
        const source = id ? useStore.getState().sessions[id] : undefined;
        if (!id || id !== dragging.current || !source || !canDrop(id)) return;
        e.preventDefault();
        e.stopPropagation();
        const r = e.currentTarget.getBoundingClientRect();
        // the call takes the dragged row's own project — pinned rows may sit in different ones
        reorder(source.projectId, id, session.id, e.clientY > r.top + r.height / 2);
        dragging.current = null;
      }}
      role="option"
      aria-selected={current}
      tabIndex={0}
      onClick={() => (open ? select(session.id) : openSaved(session.id))}
      onDoubleClick={() => openSaved(session.id)}
      onKeyDown={(e) => {
        if (e.key === "Enter") openSaved(session.id);
      }}
      onContextMenu={(e) => {
        e.preventDefault();
        onMenu(session, { x: e.clientX, y: e.clientY });
      }}
    >
      <StateDot mark={session.mark} />
      <div className="srow-text">
        <div className="stitle">{session.title}</div>
        <div className="ssub">{sub}</div>
      </div>
      {session.pinned && <span className="srow-pin" role="img" aria-label={t("sidebar.pinned")} title={t("sidebar.pinned")}><Pin size={13} aria-hidden="true" /></span>}
      <button
        type="button"
        className="more"
        aria-label={t("sidebar.more")}
        onClick={(e) => {
          e.stopPropagation();
          const r = e.currentTarget.getBoundingClientRect();
          onMenu(session, { x: r.left, y: r.top, h: r.height, w: r.width, alignRight: true });
        }}
      >
        <MoreHorizontal size={15} />
      </button>
    </div>
  );
}

function ProjectGroup({ project, onSessionMenu, onProjectMenu }: { project: Project; onSessionMenu: (s: Session, a: Anchor) => void; onProjectMenu: (p: Project, a: Anchor) => void }) {
  const sessions = useStore((s) => s.sessions);
  const pinnedIds = useStore((s) => s.pinnedSessionIds);
  const dragging = useRef<string | null>(null);
  const currentId = useStore((s) => s.currentId);
  const toggle = useStore((s) => s.toggleProject);
  const newSession = useStore((s) => s.newSession);
  const reorderProject = useStore((s) => s.reorderProject);
  const [drop, setDrop] = useState<"before" | "after" | null>(null);
  // every member is in sessionIds; the pinned ones show in the strip above, not here
  const pinned = new Set(pinnedIds);
  const list = project.sessionIds.map((id) => sessions[id]).filter((x): x is Session => !!x && !pinned.has(x.id));
  return (
    <div
      className={`proj${drop ? ` drop-${drop}` : ""}`}
      data-project-id={project.id}
      onDragOver={(e) => {
        if (!e.dataTransfer.types.includes(PROJECT_DRAG) || projectDrag.current === project.id) {
          setDrop(null);
          return;
        }
        e.preventDefault();
        e.dataTransfer.dropEffect = "move";
        const r = e.currentTarget.getBoundingClientRect();
        setDrop(e.clientY > r.top + r.height / 2 ? "after" : "before");
      }}
      onDragLeave={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDrop(null);
      }}
      onDrop={(e) => {
        setDrop(null);
        const id = e.dataTransfer.getData(PROJECT_DRAG);
        if (!id || id !== projectDrag.current || id === project.id) return;
        e.preventDefault();
        e.stopPropagation();
        const r = e.currentTarget.getBoundingClientRect();
        reorderProject(id, project.id, e.clientY > r.top + r.height / 2);
        projectDrag.current = null;
      }}
    >
      <div
        className="phead-row"
        draggable
        title={t("sidebar.reorder_projects")}
        onDragStart={(e) => {
          projectDrag.current = project.id;
          e.dataTransfer.setData(PROJECT_DRAG, project.id);
          e.dataTransfer.effectAllowed = "move";
        }}
        onDragEnd={() => { projectDrag.current = null; setDrop(null); }}
        onContextMenu={(e) => {
          e.preventDefault();
          onProjectMenu(project, { x: e.clientX, y: e.clientY });
        }}
      >
        <button type="button" className="proj-toggle" aria-expanded={!project.collapsed} onClick={() => toggle(project.id)}>
          <ChevronRight size={14} className={`chev${project.collapsed ? "" : " down"}`} />
          <span className="proj-text">
            <span className="pname">{project.name}</span>
            <span className="ppath" title={project.path}>
              {midClip(project.path)}
            </span>
          </span>
        </button>
        <button type="button" className="icon-btn sm" title={t("sidebar.create")} aria-label={t("sidebar.new")} onClick={() => newSession(project.id)}>
          <Plus size={15} />
        </button>
        <button
          type="button"
          className="icon-btn sm"
          aria-label={t("sidebar.menu")}
          onClick={(e) => {
            const r = e.currentTarget.getBoundingClientRect();
            onProjectMenu(project, { x: r.left, y: r.top, h: r.height, w: r.width, alignRight: true });
          }}
        >
          <MoreHorizontal size={15} />
        </button>
      </div>
      {!project.collapsed && (
        <div className="slist" role="listbox">
          {list.length === 0 ? <div className="snote">{t("sidebar.empty")}</div> : list.map((s) => <SessionRow key={s.id} session={s} current={s.id === currentId} onMenu={onSessionMenu} dragging={dragging} />)}
        </div>
      )}
    </div>
  );
}

/** The global pinned strip between the 新会话 button and the project list: one partition across
 *  projects, each row naming its own project. Rows reorder only inside the strip. */
function PinnedSection({ onSessionMenu }: { onSessionMenu: (s: Session, a: Anchor) => void }) {
  const projects = useStore((s) => s.projects);
  const sessions = useStore((s) => s.sessions);
  const declared = useStore((s) => s.pinnedSessionIds);
  const currentId = useStore((s) => s.currentId);
  const dragging = useRef<string | null>(null);
  const ids = pinnedOrder(projects, sessions, declared);
  // a declared id whose `session` event has not landed yet stays reserved but renders nothing here
  const rows = ids.map((id) => sessions[id]).filter((s): s is Session => !!s);
  if (rows.length === 0) return null;
  const projectOf = (s: Session) => projects.find((p) => p.id === s.projectId)?.name;
  return (
    <div className="side-pinned">
      <div className="side-head">
        <span>{t("sidebar.pinned")}</span>
      </div>
      <div className="pinned-list" role="listbox" aria-label={t("sidebar.pins")}>
        {rows.map((s) => (
          <SessionRow key={s.id} session={s} current={s.id === currentId} onMenu={onSessionMenu} dragging={dragging} projectName={projectOf(s)} />
        ))}
      </div>
    </div>
  );
}

/** The conversations the user archived: hidden from the project lists, one click brings each back. */
function ArchivedGroup() {
  const archived = useStore((s) => s.archived);
  const projects = useStore((s) => s.projects);
  const unarchive = useStore((s) => s.unarchiveSession);
  const [open, setOpen] = useState(false);
  if (archived.length === 0) return null;
  return (
    <div className="proj archived">
      <div className="phead-row">
        <button type="button" className="proj-toggle" aria-expanded={open} onClick={() => setOpen(!open)}>
          <ChevronRight size={14} className={`chev${open ? " down" : ""}`} />
          <span className="proj-text">
            <span className="pname">{t("sidebar.archived")} {archived.length}</span>
          </span>
        </button>
      </div>
      {open && (
        <div className="slist" role="list">
          {archived.map((row) => {
            const project = projects.find((p) => p.id === row.projectId);
            const when = row.modifiedAt ? formatRelative(row.modifiedAt, Date.now()) : row.modified;
            return (
              <div key={row.id} className="srow archived-row" role="listitem">
                <div className="srow-text">
                  <div className="stitle">{row.title}</div>
                  <div className="ssub">{[project?.name, when].filter(Boolean).join(" · ")}</div>
                </div>
                <button type="button" className="more" aria-label={t("sidebar.restore")} title={t("sidebar.restore")} onClick={() => unarchive(row.id)}>
                  <ArchiveRestore size={15} />
                </button>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

export function Sidebar() {
  const projects = useStore((s) => s.projects);
  const addProject = useStore((s) => s.addProject);
  const newSession = useStore((s) => s.newSession);
  const openSaved = useStore((s) => s.openSaved);
  const renameSession = useStore((s) => s.renameSession);
  const setSessionPinned = useStore((s) => s.setSessionPinned);
  const archiveSession = useStore((s) => s.archiveSession);
  const removeProject = useStore((s) => s.removeProject);
  const refreshProjects = useStore((s) => s.refreshProjects);
  const revealProject = useStore((s) => s.revealProject);
  const say = useStore((s) => s.say);
  const openSettings = useStore((s) => s.openSettings);
  // (what agents wrote that the user has not looked at, and the suggestions that wait for the user's word)
  const unseen = useStore((s) => s.memory.unseen + s.memory.pending);
  const [menu, setMenu] = useState<{ items: MenuItem[]; anchor: Anchor } | null>(null);
  const ref = useRef<HTMLElement>(null);
  useTick();

  const copySessionId = async (s: Session) => {
    try {
      await navigator.clipboard.writeText(nativeIdOf(s));
      say(t("sidebar.copied"));
    } catch {
      say(t("sidebar.copy_failed"));
    }
  };
  const onSessionMenu = (s: Session, anchor: Anchor) =>
    setMenu({
      anchor,
      items: [
        { id: "open", label: t("sidebar.open"), onSelect: () => openSaved(s.id) },
        { id: "pin", label: s.pinned ? t("sidebar.unpin") : t("sidebar.pin"), icon: s.pinned ? <PinOff size={14} /> : <Pin size={14} />, onSelect: () => setSessionPinned(s.projectId, s.id, !s.pinned) },
        { id: "rename", label: t("sidebar.rename"), icon: <Pencil size={14} />, onSelect: () => renameSession(s.id) },
        { id: "copy", label: t("sidebar.copy"), icon: <Copy size={14} />, onSelect: () => void copySessionId(s) },
        { id: "sep", separator: true },
        { id: "archive", label: t("sidebar.archive"), icon: <Archive size={14} />, onSelect: () => archiveSession(s.id) },
      ],
    });
  const onProjectMenu = (p: Project, anchor: Anchor) =>
    setMenu({
      anchor,
      items: [
        { id: "new", label: t("sidebar.new"), icon: <SquarePen size={14} />, onSelect: () => newSession(p.id) },
        { id: "refresh", label: t("sidebar.refresh"), icon: <RefreshCw size={14} />, onSelect: () => refreshProjects(p.id) },
        { id: "reveal", label: t("sidebar.explorer"), icon: <FolderOpen size={14} />, onSelect: () => revealProject(p.id) },
        { id: "sep", separator: true },
        { id: "remove", label: t("sidebar.remove"), icon: <Trash2 size={14} />, danger: true, onSelect: () => removeProject(p.id) },
      ],
    });

  return (
    <aside ref={ref} className="sidebar" aria-label={t("sidebar.title")}>
      <div className="side-top">
        <button type="button" className="newbtn" onClick={() => newSession()}>
          <SquarePen size={15} />
          {t("sidebar.new")}
          <kbd>Ctrl+N</kbd>
        </button>
      </div>
      <PinnedSection onSessionMenu={onSessionMenu} />
      <div className="side-head">
        <span>{t("memory.project")}</span>
        <div className="side-head-actions">
          <button type="button" className="icon-btn sm" title={t("sidebar.add")} aria-label={t("sidebar.add")} onClick={addProject}>
            <FolderPlus size={15} />
          </button>
          <button type="button" className="icon-btn sm" title={t("sidebar.refresh")} aria-label={t("sidebar.refresh")} onClick={() => refreshProjects()}>
            <RefreshCw size={14} />
          </button>
        </div>
      </div>
      <div className="side-scroll">
        {projects.length === 0 ? (
          <div className="side-empty">
            <ExternalLink size={18} />
            {t("sidebar.no_projects")}
          </div>
        ) : (
          projects.map((p) => <ProjectGroup key={p.id} project={p} onSessionMenu={onSessionMenu} onProjectMenu={onProjectMenu} />)
        )}
        <ArchivedGroup />
      </div>
      <div className="side-foot">
        <button type="button" className="foot-btn" onClick={() => openSettings("memory")} title={t("sidebar.shared")}>
          <Brain size={15} />
          {t("memory.shared")}
          {unseen > 0 && (
            <span className="foot-badge" aria-label={t("sidebar.unseen", { count: unseen })}>
              {unseen}
            </span>
          )}
        </button>
        <button type="button" className="foot-btn" onClick={() => openSettings("appearance")}>
          <Gear size={15} />
          {t("common.settings")}
          <kbd>Ctrl+,</kbd>
        </button>
      </div>
      {menu && <Menu items={menu.items} anchor={menu.anchor} onClose={() => setMenu(null)} />}
    </aside>
  );
}
