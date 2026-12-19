import { t } from "../lib/locale";
import { memo, useEffect, useMemo, useRef, useState, type CSSProperties, type RefObject } from "react";
import { Background, BackgroundVariant, getViewportForBounds, Handle, Position, ReactFlow, useReactFlow, type Edge, type EdgeProps, type Node, type NodeProps, type Viewport } from "@xyflow/react";
import "@xyflow/react/dist/base.css";
import type { AgentInfo, Session } from "../../types";
import { useStore } from "../store";
import { agentName, agentState, groupAgentIdentities } from "../lib/agentTeam";
import { FLOW_NODE_WIDTH, FLOW_PORTRAIT_SIZE, buildAgentFlowTree, flowBranchBounds, keepExpandedGroups, type FlowRoute } from "../lib/agentFlowTree";
import { FLOW_SPARK_PERIOD_MS, FLOW_SPARK_SPACING, flowArrivalDelay, flowSparkPhase } from "../lib/agentFlowSignal";
import { dragonNestArt } from "../lib/dragonNestArt";
import { dragonIdentity, dragonPalette, type DragonIdentity, type DragonStatus } from "../lib/dragonSprites";
import { DragonSprite } from "./DragonSprite";

type DragonNode = Node<{ identity: DragonIdentity; paletteKey: string; status: DragonStatus; name: string; caption?: string; open?: () => void }, "dragon">;
type NestNode = Node<{ identity: string; count: number; status: DragonStatus; expanded: boolean; toggle: () => void }, "nest">;
type CurrentEdge = Edge<{ status: DragonStatus; route: FlowRoute }, "current">;
const FLOW_STYLE = { "--flow-portrait-size": `${FLOW_PORTRAIT_SIZE}px`,
  "--flow-spark-spacing": `${FLOW_SPARK_SPACING}px`, "--flow-spark-period": `${FLOW_SPARK_PERIOD_MS}ms` } as CSSProperties;
const FIT = { padding: 0.085, maxZoom: 1 };
const MIN_ZOOM = 0.08; // Keep wheel zoom and the explicit overview unrestricted by the readable scale.
const READABLE_FIT = 0.8;
const BRANCH_ZOOM = 0.85;
const PAN_BUTTONS = [1];
const PRO_OPTIONS = { hideAttribution: true };

function FlowDragon({ data }: NodeProps<DragonNode>) {
  useStore((s) => s.uiLanguage);
  const { identity, paletteKey, status, name, caption, open } = data;
  const portrait = <>
    <span className="agent-flow-ring"><DragonSprite identity={identity} palette={dragonPalette(identity, paletteKey)} status={status} scale={3} /></span>
    <span className="agent-flow-name">{name}</span>
    {caption && <span className="agent-flow-model" title={caption}>{caption}</span>}
  </>;
  return <div className={`agent-flow-node ${status}`}>
    {open ? <button type="button" className="agent-flow-character" onClick={open} aria-label={t("flow.view", { name, status: agentState(status).text })} title={name}>{portrait}</button>
      : <div className="agent-flow-character">{portrait}</div>}
    <Handle type={identity === "main" ? "source" : "target"} position={identity === "main" ? Position.Right : Position.Left} isConnectable={false} />
  </div>;
}

function FlowNest({ data }: NodeProps<NestNode>) {
  useStore((s) => s.uiLanguage);
  const { identity, count, status, expanded, toggle } = data;
  const { gif, png } = dragonNestArt(identity);
  const action = expanded ? t("common.collapse") : t("team.expand");
  const label = t("flow.group", { action, identity, count, status: agentState(status).text });
  return <div className={`agent-flow-node ${status}`}>
    <button type="button" className="agent-flow-character" onClick={toggle} aria-expanded={expanded} aria-label={label} title={label}>
      <span className="agent-flow-ring"><picture className="agent-flow-nest-art">
        <source media="(prefers-reduced-motion: reduce)" srcSet={png} />
        <img src={gif} width={48} height={48} alt="" draggable={false} />
      </picture></span>
      <span className="agent-flow-name">{identity}</span>
      <span className="agent-flow-model">{count} {t("flow.members")} {action} {expanded ? "▾" : "▸"}</span>
    </button>
    <Handle type="target" position={Position.Left} isConnectable={false} />
    <Handle type="source" position={Position.Right} isConnectable={false} />
  </div>;
}

function FlowCurrent({ data }: EdgeProps<CurrentEdge>) {
  if (!data) return null;
  const { status, route: { path, spur, trunk, length, endX, endY, signal } } = data;
  return <>
    {trunk && <path d={trunk} className="agent-flow-wire agent-flow-trunk" />}
    <g className={`agent-flow-edge ${status}`}>
      <path d={path} className={`agent-flow-wire${spur ? " agent-flow-spur" : ""}`} />
      {signal && <g key={signal.epoch} className="agent-flow-signal" aria-hidden="true"
        style={{ "--spark-phase": `${flowSparkPhase(signal.prefix)}px` } as CSSProperties}>
        {/* Dashes are measured in flow pixels, including the distance already traveled on the common trunk. */}
        <path d={signal.path} className="agent-flow-trail" />
        <path d={signal.path} className="agent-flow-particle" />
        <path d={signal.path} className="agent-flow-particle-core" />
        <circle cx={endX} cy={endY} r={2.6} className="agent-flow-arrival" style={{ animationDelay: `${flowArrivalDelay(length)}ms` }} />
      </g>}
    </g>
  </>;
}

const nodeTypes = { dragon: FlowDragon, nest: FlowNest };
const edgeTypes = { current: FlowCurrent };

type Bounds = ReturnType<typeof buildAgentFlowTree>["bounds"];
function RefitFlow({ chart, bounds: { x, y, width, height }, branch }: { chart: RefObject<HTMLDivElement | null>; bounds: Bounds; branch: Bounds | null }) {
  useStore((s) => s.uiLanguage);
  const { getViewport, getNodesBounds, setViewport } = useReactFlow();
  const [overview, setOverview] = useState<Viewport | null>(null);
  const { x: bx, y: by, width: bw, height: bh } = branch ?? {};
  useEffect(() => {
    const panel = chart.current;
    if (!panel) return;
    let frame = 0;
    const refit = () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        const { clientWidth: w, clientHeight: h } = panel;
        if (!w || !h) return;
        const full = getViewportForBounds({ x, y, width, height }, w, h, MIN_ZOOM, FIT.maxZoom, FIT.padding);
        if (full.zoom < READABLE_FIT && bx !== undefined && by !== undefined && bw !== undefined && bh !== undefined) {
          const focus = getViewportForBounds({ x: bx, y: by, width: bw, height: bh }, w, h, BRANCH_ZOOM, BRANCH_ZOOM, 0);
          void setViewport(focus);
          setOverview(full);
        } else {
          void setViewport(full);
          setOverview(null);
        }
      });
    };
    const observer = new ResizeObserver(refit);
    observer.observe(panel);
    refit();
    return () => { observer.disconnect(); cancelAnimationFrame(frame); };
  }, [chart, x, y, width, height, bx, by, bw, bh, setViewport]);

  useEffect(() => {
    const panel = chart.current;
    if (!panel) return;
    const reveal = ({ target }: FocusEvent) => {
      if (!(target instanceof HTMLButtonElement) || !target.matches(".agent-flow-character:focus-visible")) return;
      const id = target.closest<HTMLElement>(".react-flow__node")?.dataset.id;
      if (!id) return;
      // Use flow coordinates, not the browser's scroll-to-focus position inside an overflow container.
      const node = getNodesBounds([id]);
      const { x, y, zoom } = getViewport();
      const { clientWidth: w, clientHeight: h } = panel;
      const left = x + node.x * zoom, top = y + node.y * zoom;
      if (left >= 0 && top >= 0 && left + node.width * zoom <= w && top + node.height * zoom <= h) return;
      void setViewport(getViewportForBounds(node, w, h, zoom, zoom, 0));
    };
    panel.addEventListener("focusin", reveal);
    return () => panel.removeEventListener("focusin", reveal);
  }, [chart, getNodesBounds, getViewport, setViewport]);

  return overview && <button type="button" className="agent-flow-overview" title={t("flow.fit")} onClick={() => void setViewport(overview)}>{t("flow.overview")}</button>;
}

type FlowProps = { sessionId: string; modelId: string; mark: Session["mark"]; agents: AgentInfo[]; onOpen: (id: string) => void };

export const AgentFlow = memo(function AgentFlow(props: FlowProps) {
  return <SessionFlow key={props.sessionId} {...props} />;
});

function SessionFlow({ sessionId, modelId, mark, agents, onOpen }: FlowProps) {
  useStore((s) => s.uiLanguage);
  const chart = useRef<HTMLDivElement>(null);
  const label = useStore((s) => s.models.find((model) => model.id === modelId)?.label) || modelId;
  const groups = useMemo(() => groupAgentIdentities(agents), [agents]);
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(() => new Set());
  const [lastToggled, setLastToggled] = useState<string | null>(null);
  useEffect(() => setExpanded((current) => keepExpandedGroups(groups, current)), [groups]);
  const tree = useMemo(() => buildAgentFlowTree(groups, expanded), [groups, expanded]);
  const branch = useMemo(() => flowBranchBounds(tree, lastToggled), [tree, lastToggled]);
  const toggle = (id: string) => {
    setLastToggled(id);
    setExpanded((current) => {
      const next = new Set(current);
      if (!next.delete(id)) next.add(id);
      return next;
    });
  };
  const mainStatus = mark === "attention" ? "waiting" : mark === "running" ? "working" : mark === "dead" ? "failed" : "pending";
  const nodes: (DragonNode | NestNode)[] = [{ id: tree.main.id, type: "dragon", width: FLOW_NODE_WIDTH, height: tree.main.height,
    position: { x: tree.main.x, y: tree.main.y },
    data: { identity: "main", paletteKey: sessionId, status: mainStatus, name: t("flow.main"), caption: label } }];
  for (const node of tree.nodes) {
    const place = { id: node.id, width: FLOW_NODE_WIDTH, height: node.height, position: { x: node.x, y: node.y } };
    if (node.kind === "nest") {
      nodes.push({ ...place, type: "nest", data: { identity: node.group.identity, count: node.group.members.length, status: node.group.status,
        expanded: node.expanded, toggle: () => toggle(node.id) } });
    } else {
      const { agent, caption } = node;
      nodes.push({ ...place, type: "dragon", data: { identity: dragonIdentity(agent.fusionRole), paletteKey: agent.id, status: agent.status,
        name: agentName(agent), caption, open: () => onOpen(agent.id) } });
    }
  }
  // A nonworking outer tap can own the neutral trunk. Keep it below the live carrier, and both below the portraits.
  const edges: CurrentEdge[] = tree.edges.map(({ status, route, ...edge }) => ({ ...edge, type: "current",
    zIndex: route.signal ? -1 : -2, data: { status, route } }));
  return <div ref={chart} className="agent-flow" style={FLOW_STYLE} role="region" aria-label={t("flow.title")} title={t("flow.hint")}>
    <ReactFlow nodes={nodes} edges={edges} nodeTypes={nodeTypes} edgeTypes={edgeTypes} proOptions={PRO_OPTIONS}
      nodesDraggable={false} nodesConnectable={false} elementsSelectable={false} nodesFocusable={false} edgesFocusable={false}
      disableKeyboardA11y deleteKeyCode={null} zoomOnScroll preventScrolling zoomOnDoubleClick={false} panOnDrag={PAN_BUTTONS}
      minZoom={MIN_ZOOM} maxZoom={2.5} fitView fitViewOptions={FIT}>
      <Background variant={BackgroundVariant.Dots} gap={18} size={1} color="var(--flow-grid)" />
      <RefitFlow chart={chart} bounds={tree.bounds} branch={branch} />
    </ReactFlow>
  </div>;
}
