export type Status = "passed" | "unchecked" | "failed" | "waived";
export type CriterionId = "free" | "fee" | "gift";
export type EdgeResult = "passed" | "failed";
export type Decision = "accepted" | "recheck" | "blocked" | "ready";

export const OLD_THRESHOLD = 50;
export const NEW_THRESHOLD = 40;

export type TryState = { threshold: number; edge: EdgeResult | null };
export type TryAction = { type: "change" } | { type: "edge"; result: EdgeResult } | { type: "reset" };

export type Evidence = { version: 1 | 2; amount: number; result: EdgeResult };
export type CriterionView = { id: CriterionId; status: Status; evidence: Evidence[] };

type Criterion = { id: CriterionId; usesThreshold: boolean; waived: boolean };

const CRITERIA: Criterion[] = [
  { id: "free", usesThreshold: true, waived: false },
  { id: "fee", usesThreshold: false, waived: false },
  { id: "gift", usesThreshold: false, waived: true },
];

const MOVED_FIRST: CriterionId[] = ["fee", "free", "gift"];

export const INITIAL_STATE: TryState = { threshold: OLD_THRESHOLD, edge: null };

export function reduce(state: TryState, action: TryAction): TryState {
  switch (action.type) {
    case "change":
      return { threshold: NEW_THRESHOLD, edge: null };
    case "edge":
      return state.threshold === NEW_THRESHOLD ? { ...state, edge: action.result } : state;
    case "reset":
      return INITIAL_STATE;
  }
}

function fingerprint(criterion: Criterion, threshold: number): string {
  return criterion.usesThreshold ? `${criterion.id}:${threshold}` : criterion.id;
}

function recordedEvidence(criterion: Criterion, state: TryState): Evidence[] {
  const evidence: Evidence[] = [{ version: 1, amount: criterion.usesThreshold ? OLD_THRESHOLD : 30, result: "passed" }];
  if (criterion.id === "free" && state.edge) evidence.push({ version: 2, amount: NEW_THRESHOLD, result: state.edge });
  return evidence;
}

function evidenceFingerprint(criterion: Criterion, evidence: Evidence): string {
  return criterion.usesThreshold ? `${criterion.id}:${evidence.version === 1 ? OLD_THRESHOLD : NEW_THRESHOLD}` : criterion.id;
}

function statusOf(criterion: Criterion, state: TryState, evidence: Evidence[]): Status {
  if (criterion.waived) return "waived";
  const current = fingerprint(criterion, state.threshold);
  const latest = evidence.filter((entry) => evidenceFingerprint(criterion, entry) === current).at(-1);
  return latest ? latest.result : "unchecked";
}

export function criteriaOf(state: TryState): CriterionView[] {
  const order = state.threshold === NEW_THRESHOLD ? MOVED_FIRST : CRITERIA.map((criterion) => criterion.id);
  return order.map((id) => {
    const criterion = CRITERIA.find((entry) => entry.id === id)!;
    const evidence = recordedEvidence(criterion, state);
    return { id, status: statusOf(criterion, state, evidence), evidence };
  });
}

export function blockers(state: TryState): CriterionId[] {
  return criteriaOf(state)
    .filter(({ status }) => status === "unchecked" || status === "failed")
    .map(({ id }) => id);
}

export function decisionOf(state: TryState): Decision {
  const open = criteriaOf(state);
  if (open.some(({ status }) => status === "failed")) return "blocked";
  if (open.some(({ status }) => status === "unchecked")) return "recheck";
  return state.threshold === NEW_THRESHOLD ? "ready" : "accepted";
}
