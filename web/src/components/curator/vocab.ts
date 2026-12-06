import type { Lens, ProposalState, Runtime } from "./queries";

export const LENSES = [
  "tool_errors",
  "environment",
  "corrections",
  "failed_runs",
  "runtime",
  "tech_debt",
  "code_health",
  "docs_drift",
  "harness",
  "skills_memory",
  "cost",
  "security",
  "product_goals",
  "product",
  "kg_health",
] as const satisfies readonly Lens[];

export const PROPOSAL_STATES = ["open", "deferred", "accepted", "rejected", "dropped"] as const satisfies readonly ProposalState[];

export const TIERS = [0, 1, 2, 3] as const;
export type Tier = (typeof TIERS)[number];

export const AUTO_MERGE_TIERS = [0] as const;

export const PLANNED_TIERS = [0, 1, 2] as const satisfies readonly Tier[];

export const RUNTIMES = ["claude-code", "opencode", "codex"] as const satisfies readonly Runtime[];

export const DEFER_DAYS = { min: 1, max: 90, default: 7 } as const;
export const MAX_NOTE_CHARS = 2000;

export const LIMITS = {
  goals: 20,
  goalChars: 2000,
  nightPlans: 50,
  protectedPaths: 200,
  pathChars: 500,
  hiddenChecks: 50,
  checkChars: 2000,
  budgetUsd: 1000,
  probeK: { min: 1, max: 10 },
  probeBudgetUsd: 7000,
  turns: { min: 1, max: 10_000 },
  runMinutes: { min: 10, max: 720 },
  runsPerNight: { min: 1, max: 100 },
  decisionsPerDay: { min: 0, max: 100 },
  circuitBreaker: { min: 1, max: 10 },
  outcomeDays: { min: 1, max: 90 },
  lenses: { min: 1, max: LENSES.length },
  reviewDays: { min: 1, max: 30 },
  replayTasks: { min: 0, max: 20 },
  timeZoneChars: 64,
  modelChars: 200,
} as const;

export const MIN_HOLDOUT = 6;
export const MIN_SAVING = 0.1;

export const TIME_OF_DAY = /^([01][0-9]|2[0-3]):[0-5][0-9]$/;
export const TIME_ZONE = /^[A-Za-z][A-Za-z0-9_+-]*(\/[A-Za-z0-9_+-]+)*$/;
export const GOAL_ID = /^[a-z0-9][a-z0-9-]{0,63}$/;
export const LINE = /^[^\u0000-\u001f\u007f]+$/;

export function isLens(value: string | null | undefined): value is Lens {
  return (LENSES as readonly string[]).includes(value ?? "");
}
