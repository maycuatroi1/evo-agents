// The C.R.E.A.T.E desk: eight standard SOP flows, each run through the same six thinking steps. Data and pure
// functions only, so the server routes and the browser agree on what is locked and why.

export const CREATE_STEPS = [
  { key: "context", label: "Context", hint: "The brief: business goal, audience, channel, deadline and mandatory items." },
  { key: "research", label: "Research", hint: "Market, competitors, brand brain layers and earlier campaigns that apply." },
  { key: "empathy", label: "Empathy", hint: "The audience's tension, in their words: what they feel, fear and want." },
  { key: "angle", label: "Angle", hint: "The creative angle, scored on seven criteria before anything is produced." },
  { key: "translate", label: "Translate", hint: "The angle turned into formats: key visual, social, video storyboard, copy." },
  { key: "execute", label: "Execute", hint: "Production through the AI connectors, versions on the artboard, review pins." },
] as const;

export type StepKey = (typeof CREATE_STEPS)[number]["key"];
export const STEP_KEYS = CREATE_STEPS.map((s) => s.key) as [StepKey, ...StepKey[]];

export const FORMATS = [
  { key: "kv", label: "KV 16:9", ratio: [16, 9] },
  { key: "social", label: "Social 4:5", ratio: [4, 5] },
  { key: "storyboard", label: "Storyboard 9:16", ratio: [9, 16] },
  { key: "pr", label: "PR copy", ratio: null },
] as const;

export type FormatKey = (typeof FORMATS)[number]["key"];

/** The aspect ratio a media model is asked for when it makes a deliverable of `format`: none for copy. */
export function aspectOf(format: FormatKey | undefined): "16:9" | "4:5" | "9:16" | undefined {
  const ratio = FORMATS.find((f) => f.key === format)?.ratio;
  return ratio ? (`${ratio[0]}:${ratio[1]}` as "16:9" | "4:5" | "9:16") : undefined;
}
export const FORMAT_KEYS = FORMATS.map((f) => f.key) as [FormatKey, ...FormatKey[]];

export const SOPS = [
  { key: "integrated-campaign", label: "Integrated campaign", formats: ["kv", "social", "storyboard", "pr"] },
  { key: "key-visual", label: "Key visual design", formats: ["kv", "social"] },
  { key: "video-production", label: "Video production", formats: ["storyboard"] },
  { key: "article-pr", label: "Article and PR", formats: ["pr"] },
  { key: "event", label: "Event", formats: ["kv", "social", "pr"] },
  { key: "internal-comms", label: "Internal communication", formats: ["kv", "pr"] },
  { key: "presentation", label: "Presentation slides", formats: ["kv", "pr"] },
  // The plan itself is the deliverable: research with sources, competitors, channels, media budget and KPIs
  // (src/lib/create/imc.ts), its text kept as a copy version.
  { key: "imc-plan", label: "IMC plan", formats: ["pr"] },
] as const satisfies readonly { key: string; label: string; formats: readonly FormatKey[] }[];

export type SopKey = (typeof SOPS)[number]["key"];
export const SOP_KEYS = SOPS.map((s) => s.key) as [SopKey, ...SopKey[]];

export function sopOf(key: string) {
  return SOPS.find((s) => s.key === key) ?? null;
}

// The Angle scorecard: seven criteria, 1 to 5 each. Under PASS_MARK the production steps stay locked.
export const ANGLE_CRITERIA = [
  { key: "insight", label: "Rooted in a real audience insight" },
  { key: "brand_fit", label: "Fits the brand voice and the five brain layers" },
  { key: "distinctive", label: "Distinctive from competitors" },
  { key: "simple", label: "Simple: said in one sentence" },
  { key: "channel_fit", label: "Works across the SOP's formats and channels" },
  { key: "feasible", label: "Feasible in time and budget" },
  { key: "compliant", label: "Legally and regulatorily safe" },
] as const;

export type CriterionKey = (typeof ANGLE_CRITERIA)[number]["key"];
export type Scorecard = Record<CriterionKey, number>;

export const MAX_SCORE = ANGLE_CRITERIA.length * 5;
export const PASS_MARK = 28;
export const LOCKED_STEPS: readonly StepKey[] = ["translate", "execute"];

/** The total of a complete scorecard, or null when a criterion is missing or not a whole number from 1 to 5. */
export function scoreTotal(card: Partial<Record<string, unknown>> | null | undefined): number | null {
  if (!card) return null;
  let total = 0;
  for (const c of ANGLE_CRITERIA) {
    const v = card[c.key];
    if (typeof v !== "number" || !Number.isInteger(v) || v < 1 || v > 5) return null;
    total += v;
  }
  return total;
}

export type Gate = { locked: false } | { locked: true; reason: string };

/** Whether a step may be worked on, given the Angle total saved so far (null: not scored yet) and whether a person
 * allowed to sign approved that version of the angle. */
export function gateOf(step: StepKey, angleTotal: number | null, approved: boolean): Gate {
  if (!LOCKED_STEPS.includes(step)) return { locked: false };
  if (angleTotal === null) return { locked: true, reason: `score the angle first: ${PASS_MARK}/${MAX_SCORE} opens this step` };
  if (angleTotal < PASS_MARK) {
    return { locked: true, reason: `the angle scored ${angleTotal}/${MAX_SCORE}, under ${PASS_MARK}: rework it` };
  }
  if (!approved) return { locked: true, reason: `the angle at ${angleTotal}/${MAX_SCORE} waits for a Creative Director's approval` };
  return { locked: false };
}
