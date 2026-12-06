import type { components } from "@/lib/api/schema";

type Schemas = components["schemas"];
export type Agent = Schemas["Agent"];
export type AgentAxisRule = Schemas["AgentAxis"];
export type AgentPermissions = Schemas["AgentPermissions"];
export type AgentCreate = Schemas["AgentCreate"];
export type AgentEdit = Schemas["AgentEdit"];
export type AgentVersion = Schemas["AgentVersion"];
export type PinnedPack = Schemas["PinnedPack"];
export type AgentPack = Schemas["AgentPack"];

export const AXES = ["credential", "tool", "skill", "worker", "project", "model", "runtime", "environment"] as const satisfies readonly (keyof AgentPermissions)[];
export type Axis = (typeof AXES)[number];

export const LABEL_PREFIX = "label:";
export const POOL_PREFIX = "pool:";
export const AUTHOR_SKILL = "create-exec-plan";

export function axisRule(permissions: AgentPermissions | null | undefined, axis: Axis): AgentAxisRule {
  return permissions?.[axis] ?? { mode: "all" };
}

export function allowed(permissions: AgentPermissions | null | undefined, axis: Axis): string[] | null {
  const rule = axisRule(permissions, axis);
  return rule.mode === "allowlist" ? (rule.allow ?? []) : null;
}

const folded = (axis: Axis) => axis === "skill" || axis === "worker";

export function allows(permissions: AgentPermissions | null | undefined, axis: Axis, value: string): boolean {
  const allow = allowed(permissions, axis);
  if (allow === null) return true;
  if (!folded(axis)) return allow.includes(value);
  const wanted = value.toLowerCase();
  return allow.some((item) => item.toLowerCase() === wanted);
}

export function allowsWorker(permissions: AgentPermissions | null | undefined, name: string, labels: readonly string[], pool?: string | null): boolean {
  const allow = allowed(permissions, "worker");
  if (allow === null) return true;
  const names = new Set(allow.map((item) => item.toLowerCase()));
  if (names.has(name.toLowerCase()) || (pool && names.has(`${POOL_PREFIX}${pool.toLowerCase()}`))) return true;
  return labels.some((label) => names.has(`${LABEL_PREFIX}${label.toLowerCase()}`));
}

export function usableAgents(agents: readonly Agent[]): Agent[] {
  return agents
    .filter((agent) => agent.deleted_at === null)
    .sort((a, b) => Number(b.is_default) - Number(a.is_default) || a.handle.localeCompare(b.handle));
}

// Dispatching under an agent: what the browser can tell before the hub refuses.

export type AgentProblem =
  | { kind: "deleted" }
  | { kind: "runtime"; runtime: string; allow: string[] }
  | { kind: "model"; model: string; allow: string[] }
  | { kind: "workers"; allow: string[] }
  | { kind: "daemon" }
  | { kind: "skill"; skill: string };

export const AGENT_PROFILES_FEATURE = "agent_profiles";

export function needsProfileDaemon(agent: Agent): boolean {
  return (["tool", "skill", "model"] as const).some((axis) => allowed(agent.permissions, axis) !== null) || agent.instructions !== "";
}

type WorkerLike = { name: string; labels: string[]; features?: string[]; pool?: string | null };

export function agentWorkers<W extends WorkerLike>(workers: readonly W[], agent: Agent | null): W[] {
  if (!agent) return [...workers];
  const daemon = needsProfileDaemon(agent);
  return workers.filter(
    (worker) => allowsWorker(agent.permissions, worker.name, worker.labels, worker.pool) && (!daemon || (worker.features ?? []).includes(AGENT_PROFILES_FEATURE)),
  );
}

export function agentProblems(
  agent: Agent | null,
  asked: { runtime: string; model?: string | null; workers?: readonly WorkerLike[] | null; skill?: string | null },
): AgentProblem[] {
  if (!agent) return [];
  const problems: AgentProblem[] = [];
  if (agent.deleted_at !== null) problems.push({ kind: "deleted" });
  const runtimes = allowed(agent.permissions, "runtime");
  if (runtimes !== null && (runtimes.length === 0 || (asked.runtime !== "any" && !runtimes.includes(asked.runtime)))) {
    problems.push({ kind: "runtime", runtime: asked.runtime, allow: runtimes });
  }
  const models = allowed(agent.permissions, "model");
  if (models !== null && asked.model && !models.includes(asked.model)) problems.push({ kind: "model", model: asked.model, allow: models });
  const workers = allowed(agent.permissions, "worker");
  if (asked.workers && asked.workers.length > 0 && agentWorkers(asked.workers, agent).length === 0) {
    const named = asked.workers.some((worker) => allowsWorker(agent.permissions, worker.name, worker.labels, worker.pool));
    problems.push(named || workers === null ? { kind: "daemon" } : { kind: "workers", allow: workers });
  }
  if (asked.skill && !allows(agent.permissions, "skill", asked.skill)) problems.push({ kind: "skill", skill: asked.skill });
  return problems;
}

export function agentModels(agent: Agent | null, suggestions: string[]): string[] {
  const allow = allowed(agent?.permissions, "model");
  return allow === null ? suggestions : [...allow];
}

export function profileField(agent: Agent | null): { profile?: string } {
  return agent && !agent.is_default ? { profile: agent.handle } : {};
}
