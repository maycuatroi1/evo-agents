import { atLeast, type Role } from "../../db/access";

// The three-level sign-off: Team lead, then Creative Director, then CMO, in that order, each by a different person,
// on one set of live versions. A round ends approved after the third approval, or returned at the first request for
// changes. A round whose versions changed since its first signature is stale: the next signature opens a new round
// from the team lead, so nobody approves what they did not see.

export const TIERS = ["team_lead", "creative_director", "cmo"] as const;
export type Tier = (typeof TIERS)[number];
export const TIER_LABELS: Record<Tier, string> = {
  team_lead: "Team lead",
  creative_director: "Creative Director",
  cmo: "CMO",
};

export type Decision = "approved" | "changes_requested";

export interface Signature {
  round: number;
  tier: Tier;
  decision: Decision;
  actorId: string;
  /** The ids of the live versions the signer saw. */
  heads: string[];
  note?: string | null;
}

export type SignoffState =
  | { status: "open"; round: number; next: Tier; signed: Signature[] }
  | { status: "approved"; round: number; next: null; signed: Signature[] }
  | { status: "returned"; round: number; next: null; signed: Signature[]; reason: string | null };

function sameHeads(a: string[], b: string[]): boolean {
  const sb = [...b].sort();
  return a.length === b.length && [...a].sort().every((x, i) => x === sb[i]);
}

/** Where the sign-off stands for the live versions `heads`, from every signature of the campaign. */
export function signoffState(history: Signature[], heads: string[]): SignoffState {
  const round = history.reduce((m, s) => Math.max(m, s.round), 0);
  const signed = history.filter((s) => s.round === round);
  if (round === 0 || !sameHeads(signed[0]!.heads, heads)) {
    return { status: "open", round: round + 1, next: TIERS[0], signed: [] };
  }
  const returned = signed.find((s) => s.decision === "changes_requested");
  if (returned) {
    // A returned round stays returned until a new version changes the heads, which opens the next round above.
    return { status: "returned", round, next: null, signed, reason: returned.note ?? null };
  }
  if (signed.length >= TIERS.length) return { status: "approved", round, next: null, signed };
  return { status: "open", round, next: TIERS[signed.length]!, signed };
}

export type SignRefusal = { ok: false; status: 403 | 409; error: string };

/** The signature a person may add now, or why not. */
export function sign(
  state: SignoffState,
  actor: { id: string; role: Role },
  decision: Decision,
  heads: string[],
  gatesPassed: boolean,
  note?: string | null,
  failing: { label: string; detail: string }[] = [],
): { ok: true; signature: Signature } | SignRefusal {
  if (state.status === "approved") return { ok: false, status: 409, error: "already approved at every level" };
  if (state.status === "returned") return { ok: false, status: 409, error: "returned for changes: a new version opens the next round" };
  if (heads.length === 0) return { ok: false, status: 409, error: "no live version to sign" };
  if (!gatesPassed && decision === "approved") {
    const why = failing.map((g) => `${g.label} (${g.detail})`).join("; ");
    return { ok: false, status: 409, error: `the seven gates must pass before an approval${why ? `: ${why}` : ""}` };
  }
  if (decision === "changes_requested" && !note?.trim()) {
    return { ok: false, status: 409, error: "a request for changes says why" };
  }
  if (!atLeast(actor.role, state.next)) {
    return { ok: false, status: 403, error: `this level is for the ${TIER_LABELS[state.next]}` };
  }
  if (state.signed.some((s) => s.actorId === actor.id)) {
    return { ok: false, status: 403, error: "one person signs one level of a round" };
  }
  return {
    ok: true,
    signature: { round: state.round, tier: state.next, decision, actorId: actor.id, heads, note: note?.trim() || null },
  };
}

export type CampaignStatus = "draft" | "in_review" | "returned" | "approved";

/** The campaign's status as the sign-off of its live versions stands: a new version that opens a new round takes an
 * approved or returned campaign back to review, so the list never shows a status its live versions did not earn. */
export function campaignStatus(state: SignoffState, current: string): CampaignStatus {
  if (state.status === "approved") return "approved";
  if (state.status === "returned") return "returned";
  if (state.signed.length > 0) return "in_review";
  return current === "draft" ? "draft" : "in_review";
}
