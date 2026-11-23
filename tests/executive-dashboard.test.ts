import { describe, expect, it } from "vitest";
import { dlpBlocks, executiveMetrics, slaReadiness, teamPerformance, windows, type CampaignFact } from "@/lib/dashboard/metrics";

const H = 3_600_000;
const D = 24 * H;
const start = new Date("2026-10-01T00:00:00Z");
const now = new Date("2026-11-01T00:00:00Z");
const at = (base: Date, ms: number) => new Date(base.getTime() + ms);

function fact(id: string, created: Date, o: Partial<CampaignFact> = {}): CampaignFact {
  return { id, createdAt: created, team: "copy", firstVersionAt: null, firstRound: null, approvedAt: null, approvedFormats: [], usedTemplate: false, ...o };
}

// First week: slow, returned, no template. Last week: faster, approved first time, templates reused.
const facts: CampaignFact[] = [
  fact("b1", start, { firstVersionAt: at(start, 20 * H), firstRound: "returned" }),
  fact("b2", at(start, D), { firstVersionAt: at(start, D + 40 * H), firstRound: "approved", approvedAt: at(start, 3 * D), approvedFormats: ["kv"] }),
  fact("m1", at(start, 14 * D), { team: "design", firstVersionAt: at(start, 14 * D + 5 * H) }),
  fact("c1", at(now, -2 * D), { firstVersionAt: at(now, -2 * D + 4 * H), firstRound: "approved", approvedAt: at(now, -D), approvedFormats: ["kv", "social"], usedTemplate: true }),
  fact("c2", at(now, -3 * D), { team: "design", firstVersionAt: at(now, -3 * D + 8 * H), firstRound: "approved", usedTemplate: true }),
];
const costs = { kv: 1000, social: 300 };

describe("the executive dashboard", () => {
  it("takes the first week from the first campaign as the baseline and the last seven days as now", () => {
    const w = windows(facts, now)!;
    expect(w.baseline).toEqual({ from: start, to: at(start, 7 * D) });
    expect(w.current).toEqual({ from: at(now, -7 * D), to: now });
    expect(windows([], now)).toBeNull();
  });

  it("gives the four metrics against the baseline, each with its good direction", () => {
    const m = Object.fromEntries(executiveMetrics(facts, now, costs).map((x) => [x.key, x]));
    expect(m.time_to_concept).toMatchObject({ baseline: 30, current: 6, delta: -24, improved: true });
    expect(m.first_round_approval).toMatchObject({ baseline: 0.5, current: 1, delta: 0.5, improved: true });
    expect(m.template_reuse).toMatchObject({ baseline: 0, current: 1, improved: true });
    expect(m.outsourcing_saving).toMatchObject({ baseline: 1000, current: 1300, delta: 300, improved: true });
  });

  it("has no figure where nothing happened", () => {
    const m = executiveMetrics([fact("x", start)], now, costs);
    expect(m.find((x) => x.key === "time_to_concept")).toMatchObject({ baseline: null, current: null, delta: null, improved: null });
  });

  it("breaks the figures down per team, the preset's teams first", () => {
    const rows = teamPerformance(facts, ["design", "copy", "video"]);
    expect(rows.map((r) => [r.team, r.campaigns])).toEqual([
      ["design", 2],
      ["copy", 3],
      ["video", 0],
    ]);
    expect(rows[0]).toMatchObject({ hoursToFirstConcept: 6.5, firstRoundApproval: 1, templateReuse: 0.5 });
  });

  it("is SLA-ready only when every service answers", () => {
    expect(slaReadiness([{ name: "database", ok: true, ms: 3 }, { name: "hub", ok: false, ms: null }])).toMatchObject({ ready: false, share: 0.5 });
    expect(slaReadiness([{ name: "database", ok: true, ms: 3 }]).ready).toBe(true);
  });

  it("sums the hub's DLP blocks by kind", () => {
    const out = dlpBlocks([
      { kind: "email", surface: "hub_runtime", action: "blocked", count: 2 },
      { kind: "email", surface: "gateway_proxy", action: "blocked", count: 1 },
      { kind: "keyword", surface: "hub_runtime", action: "redacted", count: 5 },
    ]);
    expect(out).toEqual({ blocked: 3, redacted: 5, byKind: { email: 3 } });
  });
});
