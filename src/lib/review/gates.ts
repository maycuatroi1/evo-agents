import type { BrainCheck } from "../brain/check";
import { PASS_MARK, MAX_SCORE } from "../create/flow";
import type { Inspection } from "../dlp-kinds";
import type { Violation } from "../rules/model";

// The seven quality gates a campaign's deliverables pass before the sign-off starts. Each gate reads what the
// workspace already holds; the DLP gate reads the hub's inspection of the deliverables' text, and fails closed when
// there is none. The space's active brand locks and rules join the banned gate: a block fails it and names the rule,
// a warning is listed and lets it pass.

export const GATES = [
  { key: "brief", label: "Brief complete", hint: "Context, Research and Empathy are filled in" },
  { key: "angle", label: `Angle at ${PASS_MARK}/${MAX_SCORE} or more`, hint: "the scorecard total" },
  { key: "banned", label: "No banned term", hint: "layer 2 of the brand brain" },
  { key: "leadership", label: "Leadership standards met", hint: "layer 5 of the brand brain" },
  { key: "dlp", label: "Clean under the DLP policy", hint: "the hub's inspection finds nothing" },
  { key: "formats", label: "Every format delivered", hint: "a live version of each format of the SOP" },
  { key: "proofing", label: "Every pin resolved", hint: "no open review pin on a live version" },
] as const;
export type GateKey = (typeof GATES)[number]["key"];

export interface GateInput {
  filledSteps: string[];
  angleTotal: number | null;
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
}

export interface GateResult {
  key: GateKey;
  label: string;
  passed: boolean;
  detail: string;
}

const ruleLine = (v: Violation) => `rule "${v.title}" on the ${v.format}: ${v.detail}`;

export function runGates(i: GateInput): GateResult[] {
  const missingSteps = ["context", "research", "empathy"].filter((s) => !i.filledSteps.includes(s));
  const missingFormats = i.formatsNeeded.filter((f) => !i.formatsDelivered.includes(f));
  const failedStandards = i.brain?.standards.filter((s) => !s.passed) ?? [];
  const found = i.dlp?.findings.reduce((n, f) => n + f.count, 0) ?? 0;
  const blocks = (i.brandViolations ?? []).filter((v) => v.onViolation === "block");
  const warns = (i.brandViolations ?? []).filter((v) => v.onViolation === "warn");
  const verdicts: Record<GateKey, [boolean, string]> = {
    brief: [missingSteps.length === 0, missingSteps.length ? `missing: ${missingSteps.join(", ")}` : "complete"],
    angle: [
      i.angleTotal !== null && i.angleTotal >= PASS_MARK,
      i.angleTotal === null ? "no complete scorecard" : `${i.angleTotal}/${MAX_SCORE}`,
    ],
    banned: [
      i.brain !== null && i.brain.banned.length === 0 && blocks.length === 0,
      i.brain === null
        ? "not checked"
        : [...i.brain.banned.map((h) => `"${h.term}" x${h.count}`), ...blocks.map(ruleLine), ...warns.map((v) => `warning, ${ruleLine(v)}`)].join(", ") || "clean",
    ],
    leadership: [
      i.brain !== null && failedStandards.length === 0,
      i.brain === null ? "not checked" : failedStandards.length ? failedStandards.map((s) => `${s.label}: ${s.detail}`).join("; ") : "all met",
    ],
    dlp: [i.dlp !== null && found === 0, i.dlp === null ? (i.dlpMissing ?? "the hub's inspection is unavailable") : found ? i.dlp.findings.map((f) => `${f.kind} x${f.count}`).join(", ") : "clean"],
    formats: [missingFormats.length === 0, missingFormats.length ? `missing: ${missingFormats.join(", ")}` : "all delivered"],
    proofing: [i.openPins === 0, i.openPins ? `${i.openPins} open pin(s)` : "all resolved"],
  };
  return GATES.map((g) => ({ key: g.key, label: g.label, passed: verdicts[g.key][0], detail: verdicts[g.key][1] }));
}

export function allPassed(results: GateResult[]): boolean {
  return results.length === GATES.length && results.every((r) => r.passed);
}
