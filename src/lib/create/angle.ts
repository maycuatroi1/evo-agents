import type { Role } from "../../db/access";
import { MAX_SCORE, PASS_MARK } from "./flow";

// The angle's approval: a step of its own, after the scorecard reaches the mark. A person whose role may sign it
// approves one version of the angle at its total; the approval names them, the time, the version and the total. A
// later save that changes the angle makes a new version, which the approval no longer covers: Translate and Execute
// lock again until someone approves it. Kept in the angle step's payload. Pure and browser-safe.

/** The least role that signs an angle. */
export const ANGLE_SIGNER: Role = "creative_director";
const RANK: Record<Role, number> = { viewer: 0, member: 1, team_lead: 2, creative_director: 3, cmo: 4 };
export const maySignAngle = (role: Role) => RANK[role] >= RANK[ANGLE_SIGNER];

export interface AngleApproval {
  memberId: string;
  name: string;
  at: string;
  version: number;
  total: number;
}

export interface AngleState {
  total: number | null;
  version: number;
  approval: AngleApproval | null;
  /** The approval covers the angle as it stands: same version and same total, at the mark or above. */
  approved: boolean;
}

const KEPT = ["version", "approval"] as const;

/** The approval kept in an angle payload, or null. */
export function approvalOf(payload: Record<string, unknown> | null | undefined): AngleApproval | null {
  const a = payload?.approval as Partial<AngleApproval> | undefined;
  if (!a || typeof a !== "object") return null;
  if (typeof a.memberId !== "string" || typeof a.name !== "string" || typeof a.at !== "string" || typeof a.version !== "number" || typeof a.total !== "number") return null;
  return { memberId: a.memberId, name: a.name, at: a.at, version: a.version, total: a.total };
}

export function versionOf(payload: Record<string, unknown> | null | undefined): number {
  const v = payload?.version;
  return typeof v === "number" && Number.isInteger(v) && v > 0 ? v : 0;
}

/** Where the angle stands, from its saved row. */
export function angleStateOf(row: { payload: Record<string, unknown>; score: number | null } | null | undefined): AngleState {
  const total = row?.score ?? null;
  const version = versionOf(row?.payload);
  const approval = approvalOf(row?.payload);
  const approved = approval !== null && total !== null && total >= PASS_MARK && approval.version === version && approval.total === total;
  return { total, version, approval, approved };
}

const content = (payload: Record<string, unknown>) => JSON.stringify(Object.fromEntries(Object.entries(payload).filter(([k]) => !(KEPT as readonly string[]).includes(k)).sort(([a], [b]) => a.localeCompare(b))));

/** The payload an angle save keeps: what the person sent, without an approval or a version of their own; the same
 * version and approval when nothing of the angle changed, else the next version, which the approval no longer covers. */
export function nextAnglePayload(before: Record<string, unknown> | null | undefined, sent: Record<string, unknown>): Record<string, unknown> {
  const clean = Object.fromEntries(Object.entries(sent).filter(([k]) => !(KEPT as readonly string[]).includes(k)));
  const prev = versionOf(before);
  const same = before !== null && before !== undefined && content(before) === content(clean);
  const version = same ? prev : prev + 1;
  const approval = approvalOf(before);
  return { ...clean, version, ...(approval ? { approval } : {}) };
}

/** Why `role` may not approve the angle now; null when it may. */
export function angleApprovalRefusal(state: AngleState, role: Role): { status: 403 | 409 | 423; error: string } | null {
  if (!maySignAngle(role)) return { status: 403, error: "only a Creative Director or the CMO approves the angle" };
  if (state.total === null) return { status: 423, error: `score the angle first: ${PASS_MARK}/${MAX_SCORE} opens its approval` };
  if (state.total < PASS_MARK) return { status: 423, error: `the angle scored ${state.total}/${MAX_SCORE}, under ${PASS_MARK}: rework it before approval` };
  if (state.approved) return { status: 409, error: `version ${state.version} of the angle is already approved` };
  return null;
}

/** The approval a person signs on the angle as it stands. */
export function approveAngle(state: AngleState, by: { memberId: string; name: string }, now = new Date()): AngleApproval {
  return { memberId: by.memberId, name: by.name, at: now.toISOString(), version: state.version, total: state.total! };
}
