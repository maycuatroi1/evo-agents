import type { Role } from "../../db/access";
import { DEFAULT_CHAIN, levelWho, mayAct, type Chain, type Level } from "./config";

// The sign-off: the levels of the campaign's chain (config.ts), in order, each by a different person, on one set of
// live versions. A round ends approved after the last level approves, or returned at the first request for changes.
// A round whose versions changed since its first signature is stale: the next signature opens a new round from the
// first level, so nobody approves what they did not see. So is an open round whose levels no longer match the chain,
// after someone changed it. A round that ended approved stays approved for its versions whatever the chain is now.

/** The three levels every campaign had before chains: what the signatures of that time name. */
export const TIERS = DEFAULT_CHAIN.map((l) => l.key) as readonly string[];
/** A level's key. */
export type Tier = string;
export const TIER_LABELS: Record<string, string> = Object.fromEntries(DEFAULT_CHAIN.map((l) => [l.key, l.label]));

export type Decision = "approved" | "changes_requested";

export interface Signature {
  round: number;
  tier: Tier;
  decision: Decision;
  actorId: string;
  /** The ids of the live versions the signer saw. */
  heads: string[];
  note?: string | null;
  /** The approval of the chain's last level: the campaign is approved. Signatures from before chains leave it out. */
  final?: boolean;
  /** The level's label when it was signed. */
  label?: string | null;
}

interface Common {
  round: number;
  signed: Signature[];
  chain: Chain;
}

export type SignoffState =
  | (Common & { status: "open"; next: Tier; level: Level })
  | (Common & { status: "approved"; next: null })
  | (Common & { status: "returned"; next: null; reason: string | null });

function sameHeads(a: string[], b: string[]): boolean {
  const sb = [...b].sort();
  return a.length === b.length && [...a].sort().every((x, i) => x === sb[i]);
}

/** Where the sign-off stands for the live versions `heads`, from every signature of the campaign, on `chain`. */
export function signoffState(history: Signature[], heads: string[], chain: Chain = DEFAULT_CHAIN): SignoffState {
  const round = history.reduce((m, s) => Math.max(m, s.round), 0);
  const signed = history.filter((s) => s.round === round);
  const fresh = (): SignoffState => ({ status: "open", round: round + 1, next: chain[0]!.key, level: chain[0]!, signed: [], chain });
  if (round === 0 || !sameHeads(signed[0]!.heads, heads)) return fresh();
  if (signed.some((s) => s.final && s.decision === "approved")) return { status: "approved", round, next: null, signed, chain };
  const inOrder = signed.every((s, i) => chain[i]?.key === s.tier);
  const returned = signed.find((s) => s.decision === "changes_requested");
  if (returned) {
    // A returned round stays returned until a new version changes the heads, which opens the next round above.
    return { status: "returned", round, next: null, signed, chain, reason: returned.note ?? null };
  }
  if (!inOrder) return fresh();
  if (signed.length >= chain.length) return { status: "approved", round, next: null, signed, chain };
  const level = chain[signed.length]!;
  return { status: "open", round, next: level.key, level, signed, chain };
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
    return { ok: false, status: 409, error: `the gates must pass before an approval${why ? `: ${why}` : ""}` };
  }
  if (decision === "changes_requested" && !note?.trim()) {
    return { ok: false, status: 409, error: "a request for changes says why" };
  }
  if (!mayAct(state.level, actor)) {
    return { ok: false, status: 403, error: `this level is for ${levelWho(state.level)}` };
  }
  if (state.signed.some((s) => s.actorId === actor.id)) {
    return { ok: false, status: 403, error: "one person signs one level of a round" };
  }
  const last = state.signed.length === state.chain.length - 1;
  return {
    ok: true,
    signature: {
      round: state.round,
      tier: state.next,
      decision,
      actorId: actor.id,
      heads,
      note: note?.trim() || null,
      final: last && decision === "approved",
      label: state.level.label,
    },
  };
}

/** Whether `actor` may sign the level the sign-off waits on now. */
export function canSignNow(state: SignoffState, actor: { id: string; role: Role } | null): boolean {
  return state.status === "open" && actor !== null && mayAct(state.level, actor) && !state.signed.some((s) => s.actorId === actor.id);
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
