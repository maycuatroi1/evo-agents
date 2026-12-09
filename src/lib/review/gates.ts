import type { BrainCheck } from "../brain/check";
import { PASS_MARK, MAX_SCORE } from "../create/flow";
import type { Kpi } from "../create/imc";
import type { Inspection } from "../dlp-kinds";
import type { Violation } from "../rules/model";
import type { PlaceholderHit } from "./placeholders";

// The quality gates a campaign's deliverables pass before an approval. A space, or one campaign, picks which gates of
// the catalogue run (config.ts); the DLP gate always runs. Three kinds of gate:
// - the machine checks read what the workspace already holds. The DLP gate reads the hub's inspection of the
//   deliverables' text and fails closed when there is none. The space's active brand locks and rules join the banned
//   gate: a block fails it and names the rule, a warning is listed and lets it pass.
// - the rights gate reads the usage rights of every asset the live versions carry (assets/rights.ts).
// - the seven gates of the proposal need judgement: the review agent scores each with a reason through a task run of
//   the hub (judge.ts), then a person confirms or overrules it. Until both happened on the live versions, the gate
//   fails. The KPI gate reads the KPIs of the campaign's IMC plan, and fails without asking anyone when there are none.

export type GateKind = "check" | "judgement";

export const GATE_CATALOGUE = [
  { key: "brief", kind: "check", label: "Brief complete", hint: "Context, Research and Empathy are filled in" },
  { key: "angle", kind: "check", label: `Angle at ${PASS_MARK}/${MAX_SCORE} or more`, hint: "the scorecard total" },
  { key: "banned", kind: "check", label: "No banned term", hint: "layer 2 of the brand brain" },
  { key: "leadership", kind: "check", label: "Leadership standards met", hint: "layer 5 of the brand brain" },
  { key: "dlp", kind: "check", label: "Clean under the DLP policy", hint: "the hub's inspection finds nothing" },
  { key: "formats", kind: "check", label: "Every format delivered", hint: "a live version of each format of the SOP" },
  { key: "proofing", kind: "check", label: "Every pin resolved", hint: "no open review pin on a live version" },
  { key: "rights", kind: "check", label: "Usage rights still valid", hint: "every asset of the live versions is cleared and not expired" },
  { key: "business_goal", kind: "judgement", label: "Serves the business goal", hint: "the work moves the brief's business objective" },
  { key: "insight", kind: "judgement", label: "True to the insight", hint: "the work rests on the insight of the Empathy step" },
  { key: "guideline", kind: "judgement", label: "On the brand guideline", hint: "voice, look and the brand brain's rules" },
  { key: "distinctive", kind: "judgement", label: "Distinctive", hint: "stands apart from the competitors and the category" },
  { key: "legal", kind: "judgement", label: "Legal and copyright clear", hint: "claims, disclosures, third-party rights" },
  { key: "tech_spec", kind: "judgement", label: "Technical spec met", hint: "sizes, lengths and formats of each channel" },
  { key: "kpi", kind: "judgement", label: "Built for the KPIs", hint: "the KPIs of the IMC plan" },
] as const satisfies readonly { key: string; kind: GateKind; label: string; hint: string }[];

export type GateKey = (typeof GATE_CATALOGUE)[number]["key"];
type CheckKey = Extract<(typeof GATE_CATALOGUE)[number], { kind: "check" }>["key"];
export const GATE_KEYS: readonly GateKey[] = GATE_CATALOGUE.map((g) => g.key);
export const isGateKey = (k: string): k is GateKey => (GATE_KEYS as readonly string[]).includes(k);

/** The seven machine checks the workspace always had. */
export const GATES = GATE_CATALOGUE.slice(0, 7);
/** The seven gates of a creative proposal, each judged by the review agent and confirmed by a person. */
export const PROPOSAL_GATES = GATE_CATALOGUE.filter((g) => g.kind === "judgement").map((g) => g.key);
/** The gate no configuration turns off. */
export const ALWAYS_ON: readonly GateKey[] = ["dlp"];
/** What runs when neither the space nor the campaign chose: the machine checks and the rights gate. */
export const DEFAULT_GATES: readonly GateKey[] = [...GATES.map((g) => g.key), "rights"];

export const gateOf = (k: GateKey) => GATE_CATALOGUE.find((g) => g.key === k)!;
export const isJudgement = (k: GateKey) => gateOf(k).kind === "judgement";

/** The enabled gates in catalogue order, the DLP gate always among them, unknown keys dropped. */
export function enabledGates(keys: readonly string[]): GateKey[] {
  const want = new Set<string>([...keys, ...ALWAYS_ON]);
  return GATE_KEYS.filter((k) => want.has(k));
}

/** One asset of the live versions and what its usage rights allow now (assetUse in assets/rights.ts). */
export interface RightsCheck {
  name: string;
  ok: boolean;
  /** Why it may not be used, or the warning that lets it through. */
  reason: string | null;
}

/** The review agent's score of one judgement gate on one set of live versions, and the person's confirmation. */
export interface Judgement {
  gate: GateKey;
  /** The live versions the agent read. */
  heads: string[];
  /** 0 to 10; PASS_SCORE or more passes. */
  score: number;
  passed: boolean;
  reason: string;
  /** Who answered: the hub task, or why the agent could not. */
  taskId: string | null;
  confirmedBy: string | null;
  /** The person's verdict: the agent's, or the opposite when they overrule it. */
  confirmedPassed: boolean | null;
  confirmNote: string | null;
}

export const PASS_SCORE = 7;

export interface GateInput {
  filledSteps: string[];
  angleTotal: number | null;
  /** Whether a person allowed to sign approved the angle's current version; left out, the total alone decides. */
  angleApproved?: boolean;
  brain: BrainCheck | null;
  /** The hub's inspection of the deliverables' text; null when it could not be had. */
  dlp: Inspection | null;
  /** Why there is no inspection, when `dlp` is null; the gate fails closed either way. */
  dlpMissing?: string;
  formatsNeeded: string[];
  formatsDelivered: string[];
  openPins: number;
  /** What the space's active brand rules found on the live versions. */
  brandViolations?: Violation[];
  /** Placeholders left in the subtitles of the live video cut, such as [RATE_24M]: each fails the banned gate. */
  placeholders?: string[];
  /** Placeholders left in the bodies and notes of the other live versions: each fails the banned gate. */
  copyPlaceholders?: PlaceholderHit[];
  /** The assets the live versions carry; none when absent. */
  rights?: RightsCheck[];
  /** The live versions, which a judgement must have read to count. */
  heads?: string[];
  /** The kept judgements of the campaign, by gate. */
  judgements?: Partial<Record<GateKey, Judgement>>;
  /** The KPIs of the campaign's IMC plan; null when it has no plan. */
  kpis?: Kpi[] | null;
  /** Names of the people who confirmed, by member id. */
  names?: Record<string, string>;
}

export interface GateResult {
  key: GateKey;
  label: string;
  passed: boolean;
  detail: string;
  kind?: GateKind;
  /** A judgement gate's state: to ask the agent, to confirm, or confirmed. */
  judgement?: { state: "ask" | "confirm" | "done"; score: number | null; agentPassed: boolean | null; reason: string | null };
}

const ruleLine = (v: Violation) => `rule "${v.title}" on the ${v.format}: ${v.detail}`;

function sameSet(a: readonly string[], b: readonly string[]): boolean {
  const sb = [...b].sort();
  return a.length === b.length && [...a].sort().every((x, i) => x === sb[i]);
}

function judged(k: GateKey, i: GateInput): [boolean, string, NonNullable<GateResult["judgement"]>] {
  if (k === "kpi" && !(i.kpis ?? []).length) {
    return [false, "no KPI in the campaign's IMC plan", { state: "ask", score: null, agentPassed: null, reason: null }];
  }
  const j = i.judgements?.[k];
  if (!j || !sameSet(j.heads, i.heads ?? [])) {
    return [false, j ? "the live versions changed since the review agent read them: ask again" : "not judged yet: ask the review agent", { state: "ask", score: null, agentPassed: null, reason: null }];
  }
  const agent = `review agent ${j.score}/10, ${j.passed ? "pass" : "fail"}: ${j.reason}`;
  const view = { score: j.score, agentPassed: j.passed, reason: j.reason };
  if (j.confirmedPassed === null || j.confirmedBy === null) return [false, `${agent}; waiting for a person to confirm`, { state: "confirm", ...view }];
  const who = i.names?.[j.confirmedBy] ?? "a person";
  const how = j.confirmedPassed === j.passed ? `confirmed by ${who}` : `overruled by ${who}${j.confirmNote ? ` (${j.confirmNote})` : ""}`;
  return [j.confirmedPassed, `${agent}; ${how}`, { state: "done", ...view }];
}

/** The enabled gates' verdicts, in catalogue order; the DLP gate always among them. */
export function runGates(i: GateInput, enabled: readonly string[] = DEFAULT_GATES): GateResult[] {
  const missingSteps = ["context", "research", "empathy"].filter((s) => !i.filledSteps.includes(s));
  const missingFormats = i.formatsNeeded.filter((f) => !i.formatsDelivered.includes(f));
  const failedStandards = i.brain?.standards.filter((s) => !s.passed) ?? [];
  const found = i.dlp?.findings.reduce((n, f) => n + f.count, 0) ?? 0;
  const blocks = (i.brandViolations ?? []).filter((v) => v.onViolation === "block");
  const warns = (i.brandViolations ?? []).filter((v) => v.onViolation === "warn");
  const rights = i.rights ?? [];
  const refused = rights.filter((r) => !r.ok);
  const rightsWarn = rights.filter((r) => r.ok && r.reason);
  const placeholders = i.placeholders ?? [];
  const copyPlaceholders = i.copyPlaceholders ?? [];
  const checks: Record<CheckKey, () => [boolean, string]> = {
    brief: () => [missingSteps.length === 0, missingSteps.length ? `missing: ${missingSteps.join(", ")}` : "complete"],
    angle: () => [
      i.angleTotal !== null && i.angleTotal >= PASS_MARK && i.angleApproved !== false,
      i.angleTotal === null ? "no complete scorecard" : `${i.angleTotal}/${MAX_SCORE}${i.angleApproved === false ? ", not approved" : ""}`,
    ],
    banned: () => [
      i.brain !== null && i.brain.banned.length === 0 && blocks.length === 0 && placeholders.length === 0 && copyPlaceholders.length === 0,
      i.brain === null
        ? "not checked"
        : [
            ...i.brain.banned.map((h) => `"${h.term}" x${h.count}`),
            ...placeholders.map((p) => `placeholder ${p} in the subtitles`),
            ...copyPlaceholders.map((p) => `placeholder ${p.token} in the ${p.format}`),
            ...blocks.map(ruleLine),
            ...warns.map((v) => `warning, ${ruleLine(v)}`),
          ].join(", ") || "clean",
    ],
    leadership: () => [
      i.brain !== null && failedStandards.length === 0,
      i.brain === null ? "not checked" : failedStandards.length ? failedStandards.map((s) => `${s.label}: ${s.detail}`).join("; ") : "all met",
    ],
    dlp: () => [i.dlp !== null && found === 0, i.dlp === null ? (i.dlpMissing ?? "the hub's inspection is unavailable") : found ? i.dlp.findings.map((f) => `${f.kind} x${f.count}`).join(", ") : "clean"],
    formats: () => [missingFormats.length === 0, missingFormats.length ? `missing: ${missingFormats.join(", ")}` : "all delivered"],
    proofing: () => [i.openPins === 0, i.openPins ? `${i.openPins} open pin(s)` : "all resolved"],
    rights: () => [
      refused.length === 0,
      refused.length
        ? refused.map((r) => r.reason ?? r.name).join("; ")
        : rights.length
          ? [`${rights.length} asset(s) cleared`, ...rightsWarn.map((r) => `warning, ${r.reason}`)].join("; ")
          : "no asset in the live versions",
    ],
  };
  return enabledGates(enabled).map((k) => {
    const g = gateOf(k);
    if (g.kind === "judgement") {
      const [passed, detail, judgement] = judged(k, i);
      return { key: k, label: g.label, passed, detail, kind: g.kind, judgement };
    }
    const [passed, detail] = checks[k as CheckKey]();
    return { key: k, label: g.label, passed, detail, kind: g.kind };
  });
}

/** Every gate passed, and the DLP gate was among them: a partial list never passes. */
export function allPassed(results: GateResult[]): boolean {
  return results.some((r) => r.key === "dlp") && results.every((r) => r.passed);
}

/** What holds an approval back: the failing gates, and the placeholders left in any live version even when the
 * campaign turned the banned gate off. */
export function approvalHolds(results: GateResult[], placeholders: PlaceholderHit[]): { key: string; label: string; detail: string }[] {
  const holds = results.filter((r) => !r.passed).map((r) => ({ key: r.key as string, label: r.label, detail: r.detail }));
  if (placeholders.length && !holds.some((h) => h.key === "banned")) {
    holds.push({ key: "placeholders", label: "No placeholder left", detail: placeholders.map((p) => `${p.token} in the ${p.format}`).join(", ") });
  }
  return holds;
}

/** Whether an approval may be signed: every gate passed, the DLP gate among them, and no placeholder left. */
export function approvable(results: GateResult[], placeholders: PlaceholderHit[]): boolean {
  return allPassed(results) && approvalHolds(results, placeholders).length === 0;
}
