import { CREW_ROLES, type CrewRole } from "../crew/roles";
import type { Role } from "../rules/model";
import type { ComplianceResult } from "./compliance";
import type { EvalRun } from "./evals";

// A skill's life in a brand space. A version comes from an install, an upstream update or a draft of the authoring
// tab; Compliance reviews it, then the hub runs its evals. An installed version that passes is ready, and a writer
// with the skill permission turns it on; an upstream update also waits for its diff to be reviewed, and the live
// version stays pinned until then. A draft that passes waits for a Creative Director. The crew's skill axis allows
// a skill's name only to the agents it is assigned to, and only while it is on with a live version.

/** Whether an eval run is done and at or above its threshold. */
/** The evals passed: the score reaches the threshold and every workspace case (banned terms, claims, credentials)
 * passed, so a skill's own easy cases never outvote the bank's rules. */
export const passes = (run: EvalRun | null | undefined) =>
  !!run && run.state === "done" && run.total > 0 && (run.score ?? 0) >= run.threshold && run.cases.every((c) => c.origin !== "workspace" || c.pass === true);

export const SKILL_STATUSES = ["in_review", "enabled", "off"] as const;
export type SkillStatus = (typeof SKILL_STATUSES)[number];

export const VERSION_STATUSES = ["draft", "blocked", "evaluating", "failed", "ready", "pending", "rejected", "live", "superseded"] as const;
export type VersionStatus = (typeof VERSION_STATUSES)[number];
export const VERSION_ORIGINS = ["install", "update", "draft"] as const;
export type VersionOrigin = (typeof VERSION_ORIGINS)[number];
export const SOURCE_KINDS = ["git", "upload", "workspace"] as const;
export type SourceKind = (typeof SOURCE_KINDS)[number];

export const SKILL_ACTIONS = ["enable", "disable", "assign", "review_diff", "edit", "try", "send", "approve", "reject"] as const;
export type SkillAction = (typeof SKILL_ACTIONS)[number];

/** The space role an action needs; the permission profile's skill switch covers all but a Creative Director's review. */
export const NEEDED: Record<SkillAction, Role> = {
  enable: "member",
  disable: "member",
  assign: "member",
  review_diff: "member",
  edit: "member",
  try: "member",
  send: "member",
  approve: "creative_director",
  reject: "creative_director",
};
export const CD_ACTIONS: SkillAction[] = ["approve", "reject"];

const RANK: Record<Role, number> = { viewer: 0, member: 1, team_lead: 2, creative_director: 3, cmo: 4 };
const atLeast = (role: Role, needed: Role) => RANK[role] >= RANK[needed];

export interface SkillState {
  status: SkillStatus;
  liveVersionId: string | null;
}

export interface VersionState {
  id: string;
  origin: VersionOrigin;
  status: VersionStatus;
  evals: EvalRun | null;
  compliance: Pick<ComplianceResult, "blocked"> | null;
  diffReviewedAt: Date | string | null;
}

/** Why `role` may not take `action` on the skill (and the version it names) now; null when it may. */
export function skillRefusal(skill: SkillState, version: VersionState | null, action: SkillAction, role: Role): string | null {
  if (!atLeast(role, NEEDED[action])) return action === "approve" || action === "reject" ? "only a Creative Director approves a drafted skill or sends it back" : "a viewer cannot change a skill";
  switch (action) {
    case "enable":
      if (!version) return skill.liveVersionId ? (skill.status === "enabled" ? "the skill is already on" : null) : "the skill has no version that passed its review";
      if (version.origin !== "update" && version.status !== "live") return "a skill from outside the workspace goes live by a Creative Director's approval";
      if (version.status === "live") return skill.status === "enabled" ? "the skill is already on" : null;
      if (version.status !== "ready" || !passes(version.evals)) return "only a version whose evals passed can go live";
      if (version.origin === "update" && !version.diffReviewedAt) return "review the diff of the update before it goes live: the current version stays pinned";
      return null;
    case "disable":
      return skill.status === "enabled" ? null : "the skill is not on";
    case "assign":
      return null;
    case "review_diff":
      if (!version || version.origin !== "update") return "only an upstream update has a diff to review";
      return ["evaluating", "ready", "failed"].includes(version.status) ? null : `an update ${version.status} has no diff to review`;
    case "edit":
    case "try":
      if (!version || version.origin !== "draft") return "only a draft of the authoring tab can be edited or tried";
      return ["draft", "blocked", "rejected", "failed"].includes(version.status) || (action === "try" && version.status === "pending") ? null : `a draft ${version.status} cannot be changed`;
    case "send":
      if (!version || version.origin !== "draft") return "only a draft is sent for review";
      return ["draft", "blocked", "rejected", "failed"].includes(version.status) ? null : `a draft ${version.status} cannot be sent again`;
    case "approve":
      if (!version || version.status !== "pending") return "only a draft that passed Compliance and its evals can be approved";
      return passes(version.evals) && version.compliance && !version.compliance.blocked ? null : "the draft has not passed Compliance and its evals";
    case "reject":
      return version?.status === "pending" ? null : "only a draft waiting for approval can be sent back";
  }
}

/** The status a version takes once its evals are done: ready for an update of a skill already approved, waiting for
 * the Creative Director for an install or a draft, failed under the threshold. */
export function afterEvals(origin: VersionOrigin, run: EvalRun): VersionStatus {
  if (run.state === "failed" || !passes(run)) return "failed";
  return origin === "update" ? "ready" : "pending";
}

export interface AssignedSkill {
  name: string;
  status: SkillStatus;
  liveVersionId: string | null;
  agents: CrewRole[];
}

/** The skill names each crew role's skill axis allows: the skills on, live, and assigned to it. */
export function skillsByRole(skills: AssignedSkill[]): Record<CrewRole, string[]> {
  const out = Object.fromEntries(CREW_ROLES.map((r) => [r, [] as string[]])) as Record<CrewRole, string[]>;
  for (const s of skills) {
    if (s.status !== "enabled" || !s.liveVersionId) continue;
    for (const r of s.agents) if (out[r] && !out[r].includes(s.name)) out[r].push(s.name);
  }
  for (const r of CREW_ROLES) out[r].sort();
  return out;
}

/** The roles a skill is for when none is said: Copywriter for content, Compliance for compliance, else Lead. */
export function defaultAgents(category: string): CrewRole[] {
  if (category === "compliance") return ["compliance"];
  if (category === "content") return ["copywriter"];
  if (category === "paid") return ["copywriter", "visual"];
  return ["lead"];
}
