import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type MouseEvent } from "react";
import { ArrowDown, ArrowRightLeft, Copy, HelpCircle, RotateCw, X } from "lucide-react";
import type { Block, Session, Turn } from "../../types";
import { useStore } from "../store";
import { selectedChatText } from "../lib/copyChat";
import { turnSummary } from "../lib/format";
import { suggestions } from "../lib/vocab";
import { t } from "../lib/locale";
import { Markdown } from "./blocks/Markdown";
import { Message } from "./Message";
import { PathRef } from "./blocks/PathRef";
import { chatPaths } from "../lib/pathref";
import { ActivityView, TurnActivity } from "./blocks/Activity";
import { PermissionCard, QuestionCard } from "./blocks/Prompts";
import { SentAttachments } from "./Attachments";
import { TurnNav } from "./TurnNav";
import { OlderTurns, useOlderTurns } from "./OlderTurns";
import { readingIndex, turnLinks, type ReadingPosition } from "../../page/navigation";
import { Menu, type Anchor } from "./ui";

type OpenCopyMenu = (event: MouseEvent<HTMLDivElement>, text: string) => void;

function UserView({ block, sessionId, onCopyMenu }: { block: Extract<Block, { kind: "user" }>; sessionId: string; onCopyMenu?: OpenCopyMenu }) {
  const unqueue = useStore((s) => s.unqueue);
  const long = block.text.length > 520 || block.text.split("\n").length > 9;
  const [expanded, setExpanded] = useState(false);
  return (
    <div className={`block user${long && !expanded ? " clamp" : ""}${block.steer ? " steer" : ""}${block.pending ? " pending" : ""}`}>
      <div className="who">{block.steer ? (block.pending ? t("transcript.steer_pending") : t("transcript.steer")) : (block.who ?? t("transcript.you"))}</div>
      {block.pending && block.retractable && (
        <button type="button" className="linkbtn native-retract" disabled={block.retracting} title={t("steer.withdraw_hint")} onClick={() => unqueue(sessionId, block.id)}>
          {t(block.retracting ? "steer.withdrawing" : "steer.withdraw")}
        </button>
      )}
      {block.attachments && <SentAttachments items={block.attachments} />}
      <div className="body selectable" onContextMenuCapture={onCopyMenu && ((e) => onCopyMenu(e, block.text))}>
        {chatPaths(block.text).map((part, i) => typeof part === "string" ? part : <PathRef key={i} text={part.path} label={part.path} />)}
      </div>
      {block.handoff && (
        <div className="handoff-note">
          <ArrowRightLeft size={11} /> {t(block.handoff.truncated ? "transcript.excerpt" : "transcript.carried", { count: block.handoff.carried })}
        </div>
      )}
      {long && (
        <button type="button" className="linkbtn" onClick={() => setExpanded((v) => !v)}>
          {expanded ? t("common.collapse") : t("transcript.expand")}
        </button>
      )}
    </div>
  );
}

function ErrorView({ block, sessionId }: { block: Extract<Block, { kind: "error" }>; sessionId: string }) {
  const reconnect = useStore((s) => s.reconnect);
  return (
    <div className={`block error${block.resolved ? " resolved" : ""}`} role="alert">
      <X size={15} className="eicon" />
      <div className="etext selectable"><Message value={block.error ?? block.message} caption={block.message} /></div>
      {block.recoverable && !block.resolved && (
        <button type="button" className="btn small" onClick={() => reconnect(sessionId)}>
          <RotateCw size={13} /> {t("common.reconnect")}
        </button>
      )}
    </div>
  );
}

const BlockView = memo(function BlockView({ block, running, sessionId, inlineMedia, onCopyMenu }: {
  block: Block; running: boolean; sessionId: string; inlineMedia: boolean; onCopyMenu?: OpenCopyMenu;
}) {
  useStore((s) => s.uiLanguage);
  switch (block.kind) {
    case "user":
      return <UserView block={block} sessionId={sessionId} onCopyMenu={onCopyMenu} />;
    case "text":
      return block.markdown ? (
        <div className="block text-block" onContextMenuCapture={onCopyMenu && ((e) => onCopyMenu(e, block.markdown))}>
          <Markdown chat source={block.markdown} streaming={block.streaming} mediaSessionId={inlineMedia ? sessionId : undefined} />
        </div>
      ) : null;
    case "activity":
      return <ActivityView block={block} turnRunning={running} sessionId={sessionId} />;
    case "qa":
      return (
        <div className={`block qa${block.cancelled ? " skipped" : ""}`}>
          <div className="qa-head">{block.cancelled ? t("question.skipped") : t("question.answers")}</div>
          {block.pairs.map(([q, a], i) => (
            <div key={i} className="qa-pair">
              <div className="qa-q">{q}</div>
              <div className="qa-a">{a}</div>
            </div>
          ))}
        </div>
      );
    case "error":
      return <ErrorView block={block} sessionId={sessionId} />;
    case "notice":
      return <div className="block notice"><Message value={block.error ?? block.text} caption={block.text} /></div>;
    case "switch":
      return <SwitchView block={block} />;
  }
});

/** Where the conversation changed engine. States what went along (text) and what did not, so nobody assumes the new
 *  engine remembers the files it never saw. */
function SwitchView({ block }: { block: Extract<Block, { kind: "switch" }> }) {
  const kb = block.bytes < 1024 ? `${block.bytes} B` : `${(block.bytes / 1024).toFixed(block.bytes < 10240 ? 1 : 0)} KB`;
  return (
    <div className="block engine-switch" role="separator" aria-label={t("transcript.switch_to", { model: block.to.model })}>
      <div className="sw-rule">
        <span className="sw-tag">
          <ArrowRightLeft size={12} /> {t("transcript.switch")}
        </span>
      </div>
      <div className="sw-main">
        {t("transcript.from")} <b>{block.from.model}</b> <span className="sw-eng">{block.from.engine}</span> {t("transcript.to")} <b>{block.to.model}</b> <span className="sw-eng">{block.to.engine}</span>
      </div>
      <div className="sw-sub">
        {block.carried === 0 ? t("transcript.handoff_empty") : block.truncated
          ? t("transcript.handoff_recent", { count: block.carried, total: block.total, size: kb })
          : t("transcript.handoff_all", { count: block.carried, size: kb })}
        {t("transcript.handoff_scope")}
      </div>
    </div>
  );
}

function Footer({ turn, label }: { turn: Turn; label: string }) {
  if (turn.status === "running") {
    return (
      <div className="turnfoot live">
        <span className="pulse" />
        {label}
      </div>
    );
  }
  const base = turn.seconds !== undefined || turn.steps ? turnSummary(turn.seconds, turn.steps) : "";
  const prefix = turn.fusionOutcome === "waiting_user" ? t("transcript.waiting")
    : turn.fusionOutcome === "unverified" ? t("transcript.unverified")
    : turn.fusionOutcome === "cancelled" ? t("transcript.cancelled")
    : turn.status === "interrupted" ? t("transcript.stopped") : turn.status === "failed" ? t("transcript.failed") : "";
  const text = [prefix, base].filter(Boolean).join(" · ");
  return text ? <div className={`turnfoot ${turn.status}`}>{text}</div> : null;
}

export const TurnView = memo(function TurnView({ turn, sessionId, workingLabel = "", inlineMedia = false, fusionMain = false, onCopyMenu }: {
  turn: Turn; sessionId: string; workingLabel?: string; inlineMedia?: boolean; fusionMain?: boolean; onCopyMenu?: OpenCopyMenu;
}) {
  useStore((s) => s.uiLanguage);
  const feedback = turn.fusionFeedback;
  const grouped = fusionMain || !!feedback;
  const user = grouped && turn.blocks[0]?.kind === "user" ? turn.blocks[0] : undefined;
  const renderBlock = (b: Block) => (
    <BlockView key={b.id} block={b} running={turn.status === "running"} sessionId={sessionId} inlineMedia={inlineMedia} onCopyMenu={onCopyMenu} />
  );
  return (
    <section className={grouped ? "turn fusion-turn" : "turn"} data-turn-id={turn.id}>
      {user && renderBlock(user)}
      {grouped && <TurnActivity turn={turn} sessionId={sessionId} />}
      {feedback && (
        <div className="block fusion-feedback">
          {feedback.opening && <div className="fusion-opening selectable"
            onContextMenuCapture={onCopyMenu && ((e) => onCopyMenu(e, feedback.opening))}>{feedback.opening}</div>}
          {feedback.dispatches.length > 0 && <div className="fusion-dispatch" role="status">{t("transcript.assigned", { names: feedback.dispatches.join(t("common.list_separator")) })}</div>}
        </div>
      )}
      {turn.blocks.map((b) => b === user || grouped && b.kind === "activity" ? null : renderBlock(b))}
      {turn.prompts
        .filter((p) => p.status === "pending")
        .map((p) => (p.kind === "permission" ? <PermissionCard key={p.id} sessionId={sessionId} prompt={p} /> : <QuestionCard key={p.id} sessionId={sessionId} prompt={p} />))}
      <Footer turn={turn} label={workingLabel} />
    </section>
  );
});


export function Transcript({ session, positions }: { session: Session; positions: Map<string, ReadingPosition> }) {
  const scroller = useRef<HTMLDivElement>(null);
  const inner = useRef<HTMLDivElement>(null);
  const position = useRef<ReadingPosition>(positions.get(session.id) ?? { follow: true, top: 0 });
  const restoring = useRef(positions.has(session.id));
  const prevTop = useRef(0);
  const stick = useRef(position.current.follow);
  const jumpTarget = useRef<number | null>(null);
  const scheduleActive = useRef(() => {});
  const measured = useRef({ content: 0, viewport: 0 });
  const scrollTimer = useRef<number | undefined>(undefined);
  const [away, setAway] = useState(!stick.current);
  const [scrolling, setScrolling] = useState(false);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [copyMenu, setCopyMenu] = useState<{ anchor: Anchor; text: string } | null>(null);
  const language = useStore((s) => s.uiLanguage);
  const links = useMemo(() => turnLinks(session.turns, t), [session.turns, language]);
  const setDraft = useStore((s) => s.setDraft);
  const askAboutChatText = useStore((s) => s.askAboutChatText);
  const say = useStore((s) => s.say);

  const openCopyMenu = useCallback<OpenCopyMenu>((e, body) => {
    if (e.defaultPrevented || !(e.target instanceof Element)) return;
    if (e.target.closest("button, input, textarea, select, [contenteditable], .inline-media")) return;
    const anchor = { x: e.clientX, y: e.clientY };
    const path = e.target.closest(".pathref");
    const selection = selectedChatText(e.currentTarget, path ? anchor : undefined);
    if (!selection && (path || !body.trim())) return;
    e.preventDefault();
    e.stopPropagation();
    // Snapshot before a menu click can change the page selection or streaming updates can replace the text.
    setCopyMenu({ anchor, text: selection || body });
  }, []);
  const writeCopy = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      say(t("common.copied"));
    } catch {
      say(t("common.copy_failed"));
    }
  };

  const behavior = (smooth: boolean): ScrollBehavior => smooth && !window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "smooth" : "auto";
  const nodes = useRef<NodeListOf<HTMLElement> | null>(null);
  const remember = useCallback((highlight = false) => {
    const el = scroller.current;
    if (!el || !inner.current || restoring.current) return;
    const top = jumpTarget.current ?? el.scrollTop;
    const turns = nodes.current ??= inner.current.querySelectorAll<HTMLElement>(":scope > .turn[data-turn-id]");
    if (stick.current) {
      position.current = { follow: true, top };
      if (highlight && jumpTarget.current === null) setActiveId(turns[turns.length - 1]?.dataset.turnId ?? null);
    } else {
      const origin = el.getBoundingClientRect().top + top - el.scrollTop;
      const index = readingIndex(turns.length, (i) => turns[i]!.getBoundingClientRect().top, origin + 40);
      const anchor = turns[index];
      position.current = { follow: false, top, ...(anchor && { anchor: { id: anchor.dataset.turnId!, offset: anchor.getBoundingClientRect().top - origin } }) };
      if (highlight && jumpTarget.current === null) setActiveId(anchor?.dataset.turnId ?? null);
    }
    positions.set(session.id, position.current);
  }, [session.id, positions]);
  const applyLayout = () => {
    const el = scroller.current;
    if (!el || !inner.current) return;
    if (restoring.current && !inner.current.querySelector(":scope > .turn[data-turn-id]")) return;
    const sizeChanged = measured.current.content !== el.scrollHeight || measured.current.viewport !== el.clientHeight;
    if (stick.current) {
      if (sizeChanged || restoring.current) {
        jumpTarget.current = null;
        el.scrollTo({ top: el.scrollHeight, behavior: "instant" });
      }
    } else if (restoring.current || (sizeChanged && jumpTarget.current === null)) {
      const saved = position.current;
      const anchor = saved.anchor && inner.current.querySelector<HTMLElement>(`:scope > .turn[data-turn-id="${CSS.escape(saved.anchor.id)}"]`);
      const top = anchor && saved.anchor ? el.scrollTop + anchor.getBoundingClientRect().top - el.getBoundingClientRect().top - saved.anchor.offset : saved.top;
      el.scrollTo({ top, behavior: "instant" });
    }
    restoring.current = false;
    measured.current = { content: el.scrollHeight, viewport: el.clientHeight };
    prevTop.current = el.scrollTop;
    remember(true);
  };
  const toEnd = (smooth = false) => {
    const el = scroller.current;
    if (!el) return;
    restoring.current = false;
    stick.current = true;
    setAway(false);
    const top = Math.max(0, el.scrollHeight - el.clientHeight);
    jumpTarget.current = smooth && Math.abs(el.scrollTop - top) >= 2 ? top : null;
    el.scrollTo({ top, behavior: behavior(smooth) });
    remember();
    scheduleActive.current();
  };
  const jumpTo = (id: string) => {
    const el = scroller.current;
    const turn = inner.current?.querySelector<HTMLElement>(`:scope > .turn[data-turn-id="${CSS.escape(id)}"]`);
    if (!el || !turn) return;
    restoring.current = false;
    const top = Math.max(0, Math.min(el.scrollHeight - el.clientHeight, el.scrollTop + turn.getBoundingClientRect().top - el.getBoundingClientRect().top - 28));
    jumpTarget.current = Math.abs(el.scrollTop - top) < 2 ? null : top;
    stick.current = el.scrollHeight - top - el.clientHeight < 48;
    setActiveId(id);
    setAway(!stick.current);
    el.scrollTo({ top, behavior: behavior(true) });
    remember();
  };

  // The parent owns positions across keyed transcript mounts; restore before the first paint, not after a flash at the end.
  useLayoutEffect(() => () => remember(), [remember]);

  useEffect(() => {
    const el = inner.current;
    const viewport = scroller.current;
    if (!el || !viewport) return;
    let frame = 0;
    scheduleActive.current = () => {
      if (frame) return;
      frame = requestAnimationFrame(() => {
        frame = 0;
        remember(true);
      });
    };
    const ro = new ResizeObserver(applyLayout);
    ro.observe(el);
    ro.observe(viewport);
    scheduleActive.current();
    return () => {
      ro.disconnect();
      cancelAnimationFrame(frame);
      window.clearTimeout(scrollTimer.current);
    };
  }, [session.id, remember]);

  // ResizeObserver handles streaming height changes. Reset the node list once when its membership can change.
  const first = session.turns[0]?.id;
  const last = session.turns.at(-1)?.id;
  useLayoutEffect(() => {
    nodes.current = null;
    applyLayout();
  }, [first, last, session.turns.length, session.turnHistory?.generation]);

  const older = useOlderTurns(session.id, undefined, session.turnHistory, first);
  const loadOlder = () => older.load(() => {
    stick.current = false;
    setAway(true);
    jumpTarget.current = null;
    remember(true);
  });

  useEffect(() => {
    const end = () => toEnd(true);
    window.addEventListener("wc:scroll-end", end);
    return () => window.removeEventListener("wc:scroll-end", end);
  }, []);

  const onScroll = () => {
    const el = scroller.current!;
    // Browser clamping during a resize is layout, not a request to leave the latest messages.
    if (measured.current.content !== el.scrollHeight || measured.current.viewport !== el.clientHeight) {
      applyLayout();
      return;
    }
    const up = el.scrollTop < prevTop.current;
    prevTop.current = el.scrollTop;
    if (jumpTarget.current !== null && Math.abs(el.scrollTop - jumpTarget.current) < 2) jumpTarget.current = null;
    if (jumpTarget.current === null && !restoring.current) {
      stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 48;
      setAway(!stick.current);
      if (up && el.scrollTop < 48) loadOlder();
      scheduleActive.current();
    }
    setScrolling(true);
    window.clearTimeout(scrollTimer.current);
    scrollTimer.current = window.setTimeout(() => setScrolling(false), 800);
  };

  const preparing = session.preparing;
  const empty = session.turns.length === 0 && !session.queued && !preparing;
  return (
    <div className="stage">
      <TurnNav links={links} activeId={activeId} onSelect={jumpTo} />
      <div ref={scroller} className={`scroller${scrolling ? " is-scrolling" : ""}`} onScroll={onScroll} onWheel={(event) => {
        jumpTarget.current = null;
        if (event.deltaY < 0 && event.currentTarget.scrollTop < 48) loadOlder();
      }} onPointerDown={() => { jumpTarget.current = null; }}>
        <div ref={inner} className="transcript">
          {older.canLoad && <OlderTurns loading={older.loading} onLoad={loadOlder} />}
          {empty && session.historyNeedsPreparation ? (
            <div className="welcome">
              <div className="welcome-title">{t("transcript.unindexed")}</div>
              <p>{t("transcript.index_hint")}</p>
              <button className="btn" type="button" onClick={() => useStore.getState().reconnect(session.id)}>{t("transcript.prepare")}</button>
            </div>
          ) : empty ? (
            <div className="welcome">
              <div className="welcome-title">{t("transcript.ready")}</div>
              <p>{t("transcript.welcome")}</p>
              <div className="suggest">
                {suggestions().map((s) => (
                  <button key={s} type="button" className="chip-suggest" onClick={() => setDraft(session.id, s)}>
                    {s}
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <>
              {session.turns.map((t) => (
                <TurnView key={t.id} turn={t} sessionId={session.id} workingLabel={t.status === "running" ? session.workingLabel : undefined} inlineMedia={!!session.mark} fusionMain={session.fusion} onCopyMenu={openCopyMenu} />
              ))}
              {session.agentPrompts?.map(({ agentId, name, prompt }) => (
                <section className="turn" key={`${agentId}:${prompt.id}`}>
                  <div className="who">{name}</div>
                  {prompt.kind === "permission"
                    ? <PermissionCard sessionId={`${session.id}::${agentId}`} prompt={prompt} />
                    : <QuestionCard sessionId={`${session.id}::${agentId}`} prompt={prompt} />}
                </section>
              ))}
              {preparing && (
                <section className="turn preparing-turn">
                  <UserView block={{ kind: "user", ...preparing, pending: true }} sessionId={session.id} onCopyMenu={openCopyMenu} />
                  <div className="turnfoot live" role="status"><span className="pulse" />{session.workingLabel}</div>
                </section>
              )}
            </>
          )}
        </div>
      </div>
      {copyMenu && (
        <Menu
          anchor={copyMenu.anchor}
          minWidth={160}
          items={[
            { id: "copy-chat", label: t("common.copy"), icon: <Copy size={14} />, onSelect: () => void writeCopy(copyMenu.text) },
            { id: "ask-it", label: t("transcript.ask_it"), icon: <HelpCircle size={14} />, onSelect: () => askAboutChatText(session.id, copyMenu.text) },
          ]}
          onClose={() => setCopyMenu(null)}
        />
      )}
      {away && (
        <button
          type="button"
          className="jump"
          onClick={() => {
            stick.current = true;
            toEnd(true);
          }}
        >
          <ArrowDown size={14} /> {t("transcript.latest")}
        </button>
      )}
    </div>
  );
}
