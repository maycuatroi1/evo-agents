import { describe, expect, it } from "vitest";
import type { CampaignFact } from "@/lib/dashboard/metrics";
import { BLANK_BASELINE, PILOT_METRICS, ceilingFor, costVsOutsourcing, pilotCsv, pilotFigures, sourceCoverage, summarize, type PilotReport } from "@/lib/pilot/metrics";
import { cleanBaseline, cleanTargets, PilotError } from "@/lib/pilot/store";

// The Pilot screen's figures: what they read from the campaigns of a window, the verdict against each target, the
// ceiling of the Budgets screen and the CSV. The database half (the store's queries) is exercised by the screen.

const H = 3_600_000;
const D = 24 * H;
const from = new Date("2026-11-01T00:00:00Z");
const to = new Date("2026-12-13T00:00:00Z");
const w = { from, to };
const at = (ms: number) => new Date(from.getTime() + ms);

function fact(id: string, created: Date, o: Partial<CampaignFact> = {}): CampaignFact {
  return { id, createdAt: created, team: null, firstVersionAt: null, firstRound: null, approvedAt: null, approvedFormats: [], usedTemplate: false, ...o };
}

const facts: CampaignFact[] = [
  fact("a", at(D), { firstVersionAt: at(D + 4 * H), firstRound: "approved", approvedAt: at(3 * D), approvedFormats: ["kv", "social"], usedTemplate: true, rounds: 0, concepts: 4, claims: { total: 4, sourced: 3 } }),
  fact("b", at(2 * D), { firstVersionAt: at(2 * D + 8 * H), firstRound: "returned", approvedAt: at(5 * D), approvedFormats: ["kv"], rounds: 2, concepts: 2, claims: { total: 6, sourced: 6 } }),
  // Outside the window: made before it started.
  fact("old", new Date("2026-09-01T00:00:00Z"), { firstVersionAt: new Date("2026-09-01T09:00:00Z"), rounds: 9, concepts: 9 }),
];
const baseline = { ...BLANK_BASELINE, timeToConceptHours: 48, revisionRounds: 3, conceptsPerBrief: 1, currency: "VND", usdRate: 25_000, outsourcePrice: { kv: 10_000_000, social: 2_000_000 } };
const signals = { dlpBlocked: 2, aiCostUsd: 30, ceilingUsd: 100, ratings: [4, 5, 3] };
const by = (figs: ReturnType<typeof pilotFigures>) => Object.fromEntries(figs.map((f) => [f.key, f]));

describe("the pilot's figures", () => {
  it("measures the campaigns of the window with the dashboard's own computations", () => {
    const f = by(pilotFigures(facts, w, baseline, {}, signals));
    expect(f.time_to_concept!.value).toBe(6); // median of 4 h and 8 h
    expect(f.first_round_approval!.value).toBe(0.5);
    expect(f.template_reuse!.value).toBe(0.5);
    expect(f.revision_rounds!.value).toBe(1);
    expect(f.concepts_per_brief!.value).toBe(3);
    expect(f.source_coverage!.value).toBe(0.9);
    expect(f.dlp_blocks!.value).toBe(2);
    expect(f.satisfaction!.value).toBe(4);
  });

  it("carries the baseline of the old process where the pilot has one", () => {
    const f = by(pilotFigures(facts, w, baseline, {}, signals));
    expect(f.time_to_concept!.baseline).toBe(48);
    expect(f.revision_rounds!.baseline).toBe(3);
    expect(f.concepts_per_brief!.baseline).toBe(1);
    expect(f.first_round_approval!.baseline).toBeNull();
  });

  it("compares the AI cost with the ceiling and with the outsourcing price of what was approved", () => {
    const f = by(pilotFigures(facts, w, baseline, {}, signals));
    expect(f.ai_cost_vs_ceiling).toMatchObject({ value: 0.3, target: 1, status: "met" });
    // 30 USD is 750,000 VND; the three approved deliverables would have cost 22,000,000.
    expect(f.cost_vs_outsourcing!.value).toBe(0.034);
    expect(costVsOutsourcing(facts, w, { ...baseline, usdRate: null }, 30)).toBeNull();
    expect(costVsOutsourcing([], w, baseline, 30)).toBeNull();
  });

  it("says met or missed against each target, by the direction that is better", () => {
    const f = by(
      pilotFigures(facts, w, baseline, { time_to_concept: 8, first_round_approval: 0.7, dlp_blocks: 1, satisfaction: 4, ai_cost_vs_ceiling: 0.2 }, signals),
    );
    expect(f.time_to_concept!.status).toBe("met");
    expect(f.first_round_approval!.status).toBe("missed");
    expect(f.dlp_blocks!.status).toBe("missed");
    expect(f.satisfaction!.status).toBe("met");
    expect(f.ai_cost_vs_ceiling!.status).toBe("missed");
    expect(f.template_reuse!.status).toBe("no_target");
    expect(summarize(Object.values(f))).toEqual({ met: 2, measured: 5 });
  });

  it("has no figure, and says so, where nothing happened", () => {
    const f = by(pilotFigures([], w, BLANK_BASELINE, { time_to_concept: 8, satisfaction: 4 }, { dlpBlocked: 0, aiCostUsd: 0, ceilingUsd: null, ratings: [] }));
    expect(f.time_to_concept).toMatchObject({ value: null, status: "no_data" });
    expect(f.satisfaction).toMatchObject({ value: null, status: "no_data" });
    expect(f.ai_cost_vs_ceiling!.value).toBeNull();
  });

  it("counts a claim as sourced only when the plan gives it a source", () => {
    expect(sourceCoverage([fact("x", at(D), { claims: { total: 0, sourced: 0 } })], w)).toBeNull();
    expect(sourceCoverage(facts, w)).toBe(0.9);
  });
});

describe("the ceiling", () => {
  it("counts each budget once for every period the window touches", () => {
    expect(ceilingFor([], w)).toBeNull();
    // November, December: two months.
    expect(ceilingFor([{ limitUsd: 500, period: "month" }], w)).toBe(1000);
    // One quarter: Oct-Dec.
    expect(ceilingFor([{ limitUsd: 800, period: "quarter" }], w)).toBe(800);
  });
});

describe("the pilot's settings", () => {
  it("keeps the baseline and the targets a request gives and refuses the rest", () => {
    expect(cleanBaseline({ timeToConceptHours: 48, currency: " VND ", outsourcePrice: { kv: 10 } })).toMatchObject({ timeToConceptHours: 48, currency: "VND", outsourcePrice: { kv: 10 } });
    expect(() => cleanBaseline({ revisionRounds: -1 })).toThrow(PilotError);
    expect(() => cleanBaseline({ outsourcePrice: { "bad format!": 1 } })).toThrow(PilotError);
    expect(cleanTargets({ satisfaction: 4, dlp_blocks: "" })).toEqual({ satisfaction: 4 });
    expect(() => cleanTargets({ nope: 1 })).toThrow(PilotError);
  });
});

describe("the CSV", () => {
  it("has a row per measure with its value, target and verdict", () => {
    const figures = pilotFigures(facts, w, baseline, { satisfaction: 4 }, signals);
    const report: PilotReport = { pilot: { id: "p", name: "n" }, spaces: [], from: from.toISOString(), to: to.toISOString(), campaigns: 2, approvedDeliverables: 3, aiCostUsd: 30, ceilingUsd: 100, currency: "VND", figures, ...summarize(figures) };
    const lines = pilotCsv(report).trim().split("\r\n");
    expect(lines[0]).toBe("measure,unit,better,baseline,value,target,status");
    expect(lines).toHaveLength(PILOT_METRICS.length + 1);
    expect(lines).toContain("satisfaction,score,higher,,4,4,met");
    expect(lines).toContain("time_to_concept,hours,lower,48,6,,no_target");
  });
});
