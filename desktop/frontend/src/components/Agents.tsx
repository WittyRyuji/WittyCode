import { t } from "../lib/locale";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { ArrowLeft, ChevronRight, UsersRound, X } from "lucide-react";
import type { AgentInfo, Session, Usage, WorkOrderCard, WorkOrderUsage } from "../../types";
import { currentSession, useStore } from "../store";
import { agentName, agentRole, agentState, groupAgents } from "../lib/agentTeam";
import { dragonIdentity, dragonPalette } from "../lib/dragonSprites";
import { formatTokens, stepCount, usageTotal } from "../lib/format";
import { findModel, unavailablePlanSpeed } from "../lib/models";
import { AgentFlow } from "./AgentFlow";
import { DragonSprite } from "./DragonSprite";
import { TurnView } from "./Transcript";
import { OlderTurns, useOlderTurns } from "./OlderTurns";
import { MenuButton, StateDot, type MenuItem } from "./ui";

/** The conversation's team in the right rail and in the inspector. */
export function AgentBar(props: { session: Session; onClose?: () => void; inspector?: boolean }) {
  return <AgentTeam key={props.session.id} {...props} />;
}

function AgentTeam({ session, onClose, inspector }: { session: Session; onClose?: () => void; inspector?: boolean }) {
  const agents = session.agents;
  const [historyOpen, setHistoryOpen] = useState(false);
  // Keep the graph inputs stable when the session changes only because a draft was edited.
  const { active, history, flowAgents } = useMemo(() => {
    const { active, history } = groupAgents(agents ?? []);
    return { active, history, flowAgents: [...active, ...history.filter((agent) => !agent.unstartedTransfer)] };
  }, [agents]);
  const open = useStore((s) => s.agentPanel);
  const openAgent = useStore((s) => s.openAgent);
  const openFlowAgent = useCallback((id: string) => openAgent(session.id, id), [openAgent, session.id]);
  if (!agents?.length) return null;
  const modelId = session.settings.model === "fusion" ? session.context.model : session.settings.model;
  const teamTokens = inspector ? agents.reduce<number | null>((total, a) => a.tokens ? (total ?? 0) + usageTotal(a.tokens) : total, null) : null;
  const list = (items: AgentInfo[], label: string) => (
      <ul className="agent-list" aria-label={label}>
        {items.map((a) => (
          <li key={a.id}>
            <button
              type="button"
              className={`agent-chip ${a.status}${open?.agentId === a.id && open.sessionId === session.id ? " on" : ""}`}
              aria-label={t("team.subagent", { name: agentName(a), status: agentState(a.status).text })}
              aria-pressed={open?.agentId === a.id && open.sessionId === session.id}
              title={a.task.split(/\r?\n/, 1)[0].trim().slice(0, 200) || agentName(a)}
              onClick={() => openAgent(session.id, a.id)}
            >
              <DragonSprite identity={dragonIdentity(a.fusionRole)} palette={dragonPalette(dragonIdentity(a.fusionRole), a.id)} status={a.status} scale={2} />
              <span className="agent-summary">
                <span className="agent-name">{agentName(a)}</span>
                <span className="agent-caption">{agentRole(a) || t("activity.task")}{a.model ? ` · ${a.model}` : ""}</span>
              </span>
              {inspector && a.tokens && <span className="agent-chip-tokens num">{formatTokens(usageTotal(a.tokens))} Token</span>}
              <span className="agent-state">{a.unstartedTransfer ? t("team.not_started") : agentState(a.status).text}</span>
            </button>
          </li>
        ))}
      </ul>
  );
  return (
    <section className="agentbar" aria-label={t("team.title")}>
      <header className="agentbar-head">
        <UsersRound size={16} aria-hidden />
        <h3 className="agentbar-title">{t("team.title")}</h3>
        <span className="agentbar-count num">{flowAgents.length}</span>
        {teamTokens !== null && <span className="agentbar-tokens num" title={t("team.token_hint")}>{formatTokens(teamTokens)} Token</span>}
        {onClose && <button type="button" className="icon-btn sm" aria-label={t("team.close")} onClick={onClose}><X size={15} aria-hidden /></button>}
      </header>
      {!inspector && <AgentFlow sessionId={session.id} modelId={modelId} mark={session.mark} agents={flowAgents} onOpen={openFlowAgent} />}
      {active.length > 0 && list(active, t("team.current"))}
      {history.length > 0 && <div className="agent-history">
        <button type="button" className="agent-history-toggle" aria-expanded={historyOpen} onClick={() => setHistoryOpen(!historyOpen)}>
          <ChevronRight size={14} className={`chev${historyOpen ? " down" : ""}`} aria-hidden />
          <span>{t("team.history")}</span><span className="num">{history.length}</span>
        </button>
        {historyOpen && list(history, t("team.previous"))}
      </div>}
    </section>
  );
}

function AgentTask({ task }: { task: string }) {
  const text = useRef<HTMLDivElement>(null);
  const [long, setLong] = useState(false);
  const [expanded, setExpanded] = useState(false);
  useLayoutEffect(() => {
    const el = text.current!;
    const measure = () => {
      const over = el.scrollHeight > 3 * parseFloat(getComputedStyle(el).lineHeight) + 1;
      setLong(over);
      if (!over) setExpanded(false);
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, [task, expanded]);
  return (
    <div className="agentpanel-task">
      <div id="agentpanel-task-text" ref={text} className={`agentpanel-task-text selectable ${expanded ? "expanded" : "clamped"}`}>{t("team.task")}{task}</div>
      {long && <button type="button" className="linkbtn agentpanel-task-toggle" aria-expanded={expanded} aria-controls="agentpanel-task-text" onClick={() => setExpanded(!expanded)}>{expanded ? t("common.collapse") : t("team.expand")}</button>}
    </div>
  );
}

function AgentTokens({ tokens }: { tokens: Usage }) {
  return (
    <div className="agentpanel-tokens num" aria-label={t("team.tokens")}>
      <span>{t("team.total")} {formatTokens(usageTotal(tokens))} Token</span>
      <span>{t("team.input")} {tokens.input.toLocaleString()}</span><span>{t("team.output")} {tokens.output.toLocaleString()}</span>
      {tokens.cacheWrite !== null && <span>{t("team.write")} {tokens.cacheWrite.toLocaleString()}</span>}
      <span>{t("team.read")} {tokens.cacheRead.toLocaleString()}</span>
    </div>
  );
}

function OrderUsage({ label, usage }: { label: string; usage: WorkOrderUsage }) {
  const tokens = usage.tokens === null ? t("team.unknown") : `${usage.tokensKnown ? "" : t("team.minimum")}${usage.tokens.toLocaleString()} Token`;
  return <div className="agent-order-usage num">
    <span>{label}</span>
    <span>{[usage.steps !== null && stepCount(usage.steps), usage.seconds !== null && t("team.seconds", { count: usage.seconds }), tokens].filter(Boolean).join(" · ")}</span>
  </div>;
}

function AgentOrder({ card }: { card: WorkOrderCard }) {
  const reasons: Record<string, string> = { "budget.steps": t("team.out_steps"), "budget.seconds": t("team.out_time"), "budget.tokens": t("team.out_tokens") };
  const handoff = card.handoff;
  return <section className="agent-order" aria-label={t("team.order")}>
    <div className="agent-order-heading"><strong>{t("team.usage")}</strong><span className="num">{t("team.continued", { count: card.continuations })}</span></div>
    {card.round ? <OrderUsage label={t("team.execution")} usage={card.round} /> : <div className="agent-order-usage">{t("team.unsettled")}</div>}
    {card.wrapup && <OrderUsage label={t("team.wrapup")} usage={card.wrapup} />}
    {handoff && <details>
      <summary>{t("team.handoff")} {reasons[handoff.reason] ?? handoff.reason} · {handoff.confirmed ? t("team.confirmed") : t("team.recorded")}</summary>
      <div className="agent-order-handoff selectable">
        {handoff.completed.length > 0 && <div><b>{t("plan.completed")}</b>{handoff.completed.join(t("common.clause"))}</div>}
        {handoff.remaining.length > 0 && <div><b>{t("team.remaining")}</b>{handoff.remaining.join(t("common.clause"))}</div>}
        <div><b>{t("team.next")}</b>{handoff.next}</div>
        {handoff.need_steps !== null && <div><b>{t("team.estimate")}</b>{stepCount(handoff.need_steps)}</div>}
        {handoff.evidence.length > 0 && <div><b>{t("team.evidence")}</b>{handoff.evidence.join("\n")}</div>}
      </div>
    </details>}
  </section>;
}

/** The right-hand panel: one sub-agent's run, live, with its questions (an approval is answered here). */
export function AgentPanel() {
  const panel = useStore((s) => s.agentPanel);
  const turns = useStore((s) => s.agentTurns);
  const history = useStore((s) => s.agentHistory);
  const session = useStore(currentSession);
  const close = useStore((s) => s.closeAgent);
  const models = useStore((s) => s.models);
  const hidden = useStore((s) => s.hiddenModels);
  const openDialog = useStore((s) => s.openDialog);
  const transfer = useStore((s) => s.transferFusionExpert);
  const resume = useStore((s) => s.resumeFusionExpert);
  const scroller = useRef<HTMLDivElement>(null);
  const stick = useRef(true);

  const shown = !!panel && !!session && session.id === panel.sessionId;
  const agentId = panel?.agentId;
  const sessionId = panel?.sessionId;
  const first = turns[0]?.id;
  const older = useOlderTurns(sessionId, agentId, history, first);
  const anchor = useRef<{ id: string; offset: number } | null>(null);
  const prevTop = useRef(0);
  const loadOlder = () => older.load(() => {
    const el = scroller.current;
    const turn = el?.querySelector<HTMLElement>(".turn[data-turn-id]");
    if (!el || !turn || !first) return;
    stick.current = false;
    anchor.current = { id: first, offset: turn.getBoundingClientRect().top - el.getBoundingClientRect().top };
  });
  useLayoutEffect(() => {
    stick.current = true;
    anchor.current = null;
  }, [sessionId, agentId, history?.generation]);
  useLayoutEffect(() => {
    const el = scroller.current;
    if (!el) return;
    const saved = anchor.current;
    if (saved && saved.id !== first) {
      const turn = el.querySelector<HTMLElement>(`.turn[data-turn-id="${CSS.escape(saved.id)}"]`);
      if (turn) el.scrollTop += turn.getBoundingClientRect().top - el.getBoundingClientRect().top - saved.offset;
      anchor.current = null;
    } else if (stick.current) el.scrollTop = el.scrollHeight;
    prevTop.current = el.scrollTop;
  }, [turns, shown, first, sessionId, agentId]);
  useEffect(() => {
    if (!shown) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && close();
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [shown, close]);

  if (!panel || !session || !shown) return null;
  const agent = session.agents?.find((a) => a.id === panel.agentId);
  if (!agent) return null;
  const state = agentState(agent.status);
  // The run is drawn like a conversation; its prompts are answered through this id (live.ts splits it).
  const runId = `${session.id}::${agent.id}`;
  const facts = [agentRole(agent), agent.model, agent.effort && t("team.effort", { level: agent.effort })].filter(Boolean).join(" · ");
  const choices = session.fusionPolicy ? [
    ...session.fusionPolicy.workers.map((model) => ({ model, role: "worker" as const })),
    { model: session.fusionPolicy.light, role: "light" as const },
  ] : [];
  const transferItems: MenuItem[] = choices.filter((choice) => !hidden.includes(choice.model) && (choice.model !== agent.fusionModel || choice.role !== agent.fusionRole)).map(({ model, role }) => {
    const unavailable = unavailablePlanSpeed(models, model);
    const name = findModel(models, model)?.label ?? unavailable ?? model;
    return { id: `${role}:${model}`, label: `${name} · ${role === "worker" ? t("team.worker") : t("team.light")}`, disabled: !!unavailable, onSelect: () => openDialog({
      title: t("team.transfer_title", { from: agentName(agent), to: name }),
      body: t("team.transfer_hint"),
      confirmLabel: t("team.confirm"), noEnter: true, onConfirm: () => transfer(session.id, agent.id, model, role),
    }) };
  });
  const canManage = session.fusion && agent.fusionState !== "retired" && agent.fusionState !== "running" && session.mark === "ready";
  return (
    <aside className="agentpanel" aria-label={`${t("activity.task")} ${agentName(agent)}`}>
      <div className="agentpanel-back">
        <button type="button" className="linkbtn" aria-label={t("team.return")} onClick={close}><ArrowLeft size={14} aria-hidden /> {t("team.main")}</button>
        <span>{t("activity.task")}</span>
        <button type="button" className="icon-btn sm" aria-label={t("team.close_panel")} onClick={close}><X size={15} aria-hidden /></button>
      </div>
      <AgentBar session={session} inspector />
      <header className="agentpanel-head">
        <StateDot mark={state.mark} size={9} />
        <div className="agentpanel-title">
          <div className="agentpanel-name">{agentName(agent)}</div>
          {facts && <div className="agentpanel-facts">{facts}</div>}
          {agent.tokens && <AgentTokens tokens={agent.tokens} />}
        </div>
        <span className={`agent-state ${agent.status}`}>{state.text}</span>
      </header>
      {agent.task && <AgentTask key={`${session.id}::${agent.id}`} task={agent.task} />}
      {agent.workOrder && <AgentOrder key={runId} card={agent.workOrder} />}
      {canManage && <div className="agentpanel-actions">
        {(agent.fusionState === "interrupted" || agent.fusionState === "failed") && <button type="button" className="btn small" onClick={() => openDialog({
          title: t("team.continue"), body: t("team.verify"),
          confirmLabel: t("team.allow"), noEnter: true, onConfirm: () => resume(session.id, agent.id),
        })}>{t("team.allow")}</button>}
        {transferItems.length > 0 && <MenuButton className="btn small" items={transferItems} minWidth={240}>{t("team.transfer")}</MenuButton>}
      </div>}
      <div
        ref={scroller}
        className="agentpanel-run"
        onScroll={() => {
          const el = scroller.current!;
          const up = el.scrollTop < prevTop.current;
          prevTop.current = el.scrollTop;
          stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 48;
          if (up && el.scrollTop < 48) loadOlder();
        }}
        onWheel={(event) => { if (event.deltaY < 0 && event.currentTarget.scrollTop < 48) loadOlder(); }}
      >
        <div className="transcript agentpanel-transcript">
          {older.canLoad && <OlderTurns loading={older.loading} onLoad={loadOlder} />}
          {turns.length === 0 ? <div className="snote">{agent.fusionState === "idle" ? t("team.idle") : agent.fusionState === "interrupted" ? t("team.interrupted") : t("team.loading")}</div> : turns.map((t) => <TurnView key={t.id} turn={t} sessionId={runId} workingLabel={t.status === "running" ? state.text : undefined} />)}
        </div>
      </div>
    </aside>
  );
}
