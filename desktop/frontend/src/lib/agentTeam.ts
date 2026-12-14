import { t } from "./locale.ts";
import type { AgentInfo, SessionMark } from "../../types";

const STATES: Record<AgentInfo["status"], { key: string; mark: SessionMark }> = {
  pending: { key: "team.pending", mark: "ready" },
  working: { key: "team.working", mark: "running" },
  waiting: { key: "team.waiting", mark: "attention" },
  done: { key: "plan.completed", mark: "ready" },
  stopped: { key: "turns.stopped", mark: "ready" },
  failed: { key: "team.failed", mark: "dead" },
};

export function agentName(agent: AgentInfo) {
  return agent.fusionState === "retired" ? t("team.retired", { name: agent.name }) : agent.name;
}

export function agentRole(agent: AgentInfo) {
  if (agent.fusionRole === "light") return t("team.light");
  if (agent.fusionRole === "worker") return t("team.worker");
  return agent.role;
}

export function agentState(status: AgentInfo["status"]) {
  const { key, mark } = STATES[status];
  return { text: t(key), mark };
}

/** Live work stays above the collapsible archive; newest activity comes first within each group. */
export function groupAgents(agents: AgentInfo[]) {
  const active: AgentInfo[] = [];
  const history: AgentInfo[] = [];
  for (const agent of agents) {
    (!agent.unstartedTransfer && ["pending", "working", "waiting"].includes(agent.status) ? active : history).push(agent);
  }
  active.sort((a, b) => b.startedAt - a.startedAt);
  history.sort((a, b) => (b.finishedAt ?? b.startedAt) - (a.finishedAt ?? a.startedAt));
  return { active, history };
}

const GROUP_STATE_ORDER: AgentInfo["status"][] = ["waiting", "working", "pending", "failed", "stopped", "done"];
const byText = (a: string, b: string) => a < b ? -1 : a > b ? 1 : 0;

/** Model pools and workstream names do not identify an expert's assignment. */
export function groupAgentIdentities(agents: readonly AgentInfo[]) {
  const groups = new Map<string, AgentInfo[]>();
  for (const agent of agents) {
    const identity = agent.fusionIdentity?.trim() || agent.role?.trim() || "Sub-Agent";
    const members = groups.get(identity);
    if (members) members.push(agent);
    else groups.set(identity, [agent]);
  }
  return [...groups].sort(([a], [b]) => byText(a, b)).map(([identity, members]) => ({
    id: `group:${identity}`, identity,
    members: members.sort((a, b) => byText(a.id, b.id)),
    // Prefer user attention, then activity; a failure remains visible once the group is idle.
    status: GROUP_STATE_ORDER.find((status) => members.some((agent) => agent.status === status)) ?? "pending",
  }));
}

export type AgentIdentityGroup = ReturnType<typeof groupAgentIdentities>[number];
