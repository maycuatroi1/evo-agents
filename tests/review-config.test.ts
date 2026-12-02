import path from "node:path";
import { describe, expect, it } from "vitest";
import { checkBrain } from "@/lib/brain/check";
import { PASS_MARK } from "@/lib/create/flow";
import type { Kpi } from "@/lib/create/imc";
import { loadPreset } from "@/lib/presets/loader";
import { ChainSchema, DEFAULT_CHAIN, mayAct, mergePatch, patchOf, resolveConfig, type Chain } from "@/lib/review/config";
import { allPassed, DEFAULT_GATES, enabledGates, GATE_CATALOGUE, GATES, PROPOSAL_GATES, runGates, type GateInput, type Judgement } from "@/lib/review/gates";
import { checkJudgements, judgeTask } from "@/lib/review/judge";
import { redoAnswer, redoNote, redoTasks } from "@/lib/review/redo";
import { campaignStatus, canSignNow, sign, signoffState, type Signature } from "@/lib/review/signoff";

// The sign-off chain and the gate set a space, or one campaign, configures: levels in order, each signed by a different
// person; the gate catalogue with the DLP gate always on; the judgement gates scored by the review agent and confirmed
// by a person; a request for changes that sends its note and the open pins back to the crew; and the signatures of the
// three fixed tiers still read on the default chain.

const LEGAL_ID = "11111111-1111-4111-8111-111111111111";
const heads = ["v-kv-2", "v-social-1"];
const lead = { id: "m-lead", role: "team_lead" as const };
const lead2 = { id: "m-lead-2", role: "team_lead" as const };
const cd = { id: "m-cd", role: "creative_director" as const };
const cmo = { id: "m-cmo", role: "cmo" as const };
const legal = { id: LEGAL_ID, role: "member" as const };

const withLegal: Chain = [
  { key: "team_lead", label: "Team lead", minRole: "team_lead" },
  { key: "legal", label: "Legal", assignee: LEGAL_ID },
  { key: "cmo", label: "CMO", minRole: "cmo" },
];

function approve(history: Signature[], who: { id: string; role: "member" | "team_lead" | "creative_director" | "cmo" }, chain: Chain) {
  const out = sign(signoffState(history, heads, chain), who, "approved", heads, true);
  if (!out.ok) throw new Error(out.error);
  return [...history, out.signature];
}

describe("the sign-off chain", () => {
  it("has one to five levels, each with a label and a least role or a named person", () => {
    expect(ChainSchema.safeParse(DEFAULT_CHAIN).success).toBe(true);
    expect(ChainSchema.safeParse(withLegal).success).toBe(true);
    expect(ChainSchema.safeParse([]).success).toBe(false);
    const six = Array.from({ length: 6 }, (_, i) => ({ key: `l${i}`, label: `Level ${i}`, minRole: "team_lead" }));
    expect(ChainSchema.safeParse(six).success).toBe(false);
    expect(ChainSchema.safeParse(six.slice(0, 5)).success).toBe(true);
    expect(ChainSchema.safeParse([{ key: "a", label: "A" }]).success).toBe(false);
    expect(ChainSchema.safeParse([{ key: "a", label: "A", minRole: "viewer" }]).success).toBe(false);
    expect(ChainSchema.safeParse([{ key: "a", label: "", minRole: "member" }]).success).toBe(false);
    expect(ChainSchema.safeParse([{ key: "a", label: "A", minRole: "member" }, { key: "a", label: "B", minRole: "cmo" }]).success).toBe(false);
  });

  it("goes level by level, a named level only for its person, each level by a different person", () => {
    let h: Signature[] = [];
    expect(signoffState(h, heads, withLegal)).toMatchObject({ status: "open", next: "team_lead" });
    h = approve(h, lead, withLegal);
    const legalState = signoffState(h, heads, withLegal);
    expect(legalState).toMatchObject({ status: "open", next: "legal" });
    // The named person signs Legal whatever their role; a CMO who is not that person cannot.
    expect(sign(legalState, cmo, "approved", heads, true)).toMatchObject({ ok: false, status: 403 });
    expect(canSignNow(legalState, legal)).toBe(true);
    expect(canSignNow(legalState, cmo)).toBe(false);
    h = approve(h, legal, withLegal);
    const last = signoffState(h, heads, withLegal);
    expect(last).toMatchObject({ status: "open", next: "cmo" });
    // The team lead who signed the first level cannot sign another, even with the role for it.
    expect(sign(last, { id: lead.id, role: "cmo" }, "approved", heads, true)).toMatchObject({ ok: false, status: 403 });
    h = approve(h, cmo, withLegal);
    expect(signoffState(h, heads, withLegal)).toMatchObject({ status: "approved" });
    expect(h.map((s) => [s.tier, s.label, s.final])).toEqual([
      ["team_lead", "Team lead", false],
      ["legal", "Legal", false],
      ["cmo", "CMO", true],
    ]);
    expect(campaignStatus(signoffState(h, heads, withLegal), "in_review")).toBe("approved");
  });

  it("approves on the last level's approval, however short the chain", () => {
    const one: Chain = [{ key: "brand_lead", label: "Brand lead", minRole: "team_lead" }];
    const h = approve([], lead, one);
    expect(h[0]).toMatchObject({ final: true });
    expect(signoffState(h, heads, one)).toMatchObject({ status: "approved" });
    const five: Chain = ["a", "b", "c", "d", "e"].map((k) => ({ key: k, label: k.toUpperCase(), minRole: "team_lead" }));
    let f: Signature[] = [];
    for (const who of [lead, lead2, cd, cmo]) f = approve(f, who, five);
    expect(signoffState(f, heads, five)).toMatchObject({ status: "open", next: "e" });
    f = approve(f, { id: "m-lead-3", role: "team_lead" }, five);
    expect(signoffState(f, heads, five)).toMatchObject({ status: "approved" });
  });

  it("restarts an open round when its chain changed, and keeps an approved round approved", () => {
    const h = approve([], lead, DEFAULT_CHAIN);
    const legalFirst: Chain = [{ key: "legal", label: "Legal", assignee: LEGAL_ID }, ...DEFAULT_CHAIN];
    expect(signoffState(h, heads, legalFirst)).toMatchObject({ status: "open", round: 2, next: "legal", signed: [] });
    const done = approve(approve(h, cd, DEFAULT_CHAIN), cmo, DEFAULT_CHAIN);
    expect(signoffState(done, heads, legalFirst)).toMatchObject({ status: "approved", round: 1 });
  });

  it("refuses a viewer any level", () => {
    expect(mayAct({ key: "x", label: "X", minRole: "member" }, { id: "v", role: "viewer" })).toBe(false);
    expect(mayAct({ key: "x", label: "X", assignee: "v" }, { id: "v", role: "viewer" })).toBe(false);
  });
});

describe("the signatures of the three fixed tiers", () => {
  // Rows from before chains: tier text, no label, no final flag. The migration marks the CMO's approval final.
  const legacy: Signature[] = [
    { round: 1, tier: "team_lead", decision: "approved", actorId: "m0", heads: ["v1"] },
    { round: 1, tier: "creative_director", decision: "approved", actorId: "m1", heads: ["v1"] },
    { round: 1, tier: "cmo", decision: "approved", actorId: "m2", heads: ["v1"] },
  ];

  it("read on the default chain, whose levels are the three tiers", () => {
    expect(DEFAULT_CHAIN.map((l) => [l.key, l.minRole])).toEqual([
      ["team_lead", "team_lead"],
      ["creative_director", "creative_director"],
      ["cmo", "cmo"],
    ]);
    expect(signoffState(legacy, ["v1"])).toMatchObject({ status: "approved", round: 1 });
    expect(signoffState(legacy.slice(0, 2), ["v1"])).toMatchObject({ status: "open", next: "cmo" });
    const returned: Signature[] = [{ round: 1, tier: "team_lead", decision: "changes_requested", actorId: "m0", heads: ["v1"], note: "tone" }];
    expect(signoffState(returned, ["v1"])).toMatchObject({ status: "returned", reason: "tone" });
  });

  it("stay approved under a chain set later, once migrated", () => {
    const migrated = legacy.map((s) => ({ ...s, final: s.tier === "cmo" }));
    expect(signoffState(migrated, ["v1"], withLegal)).toMatchObject({ status: "approved" });
  });
});

describe("the configuration of a space and of a campaign", () => {
  const spaceChain: Chain = [{ key: "lead", label: "Lead", minRole: "team_lead" }];

  it("takes the campaign's choice over the space's over the default", () => {
    expect(resolveConfig(null, null)).toMatchObject({ chain: DEFAULT_CHAIN, gates: DEFAULT_GATES, source: { chain: "default", gates: "default" } });
    const space = { chain: spaceChain, gates: ["brief", "dlp", "kpi"] };
    expect(resolveConfig(space, null)).toMatchObject({ chain: spaceChain, gates: ["brief", "dlp", "kpi"], source: { chain: "space", gates: "space" } });
    const campaign = { chain: withLegal };
    expect(resolveConfig(space, campaign)).toMatchObject({ chain: withLegal, gates: ["brief", "dlp", "kpi"], source: { chain: "campaign", gates: "space" } });
  });

  it("keeps the DLP gate on whatever a configuration says", () => {
    expect(resolveConfig({ gates: ["brief"] }).gates).toEqual(["brief", "dlp"]);
    expect(resolveConfig({ gates: [] }).gates).toEqual(["dlp"]);
    expect(enabledGates(["kpi", "brief"])).toEqual(["brief", "dlp", "kpi"]);
    expect(runGates({ ...ready, dlp: null }, ["brief"]).map((g) => [g.key, g.passed])).toEqual([
      ["brief", true],
      ["dlp", false],
    ]);
    expect(allPassed(runGates(ready, ["brief"]))).toBe(true);
    // A result list without the DLP gate never passes.
    expect(allPassed(runGates(ready, ["brief"]).filter((g) => g.key !== "dlp"))).toBe(false);
  });

  it("falls back on a stored row that lost its shape, and merges a change into the stored one", () => {
    expect(patchOf({ chain: [], gates: ["nope"] })).toEqual({});
    expect(resolveConfig({ chain: "x" }).chain).toEqual(DEFAULT_CHAIN);
    const stored = mergePatch(null, { chain: spaceChain });
    expect(stored).toEqual({ chain: spaceChain });
    expect(mergePatch(stored, { gates: ["kpi"] })).toEqual({ chain: spaceChain, gates: ["dlp", "kpi"] });
    expect(mergePatch(stored, { chain: null })).toBeNull();
  });
});

const brain = { banned: [], standards: [] };
const clean = "Open an account in minutes: apply now.";
const ready: GateInput = {
  filledSteps: ["context", "research", "empathy", "angle", "execute"],
  angleTotal: PASS_MARK,
  brain: checkBrain(clean, brain),
  dlp: { mode: "block", blocked: false, text: clean, findings: [] },
  formatsNeeded: ["kv"],
  formatsDelivered: ["kv"],
  openPins: 0,
  heads,
};
const kpis: Kpi[] = [{ name: "Accounts opened", target: 5000, unit: "accounts", channel: "social" }];

describe("the gate catalogue", () => {
  it("has the machine checks, the usage-rights gate and the seven proposal gates", () => {
    expect(GATE_CATALOGUE.filter((g) => g.kind === "check").map((g) => g.key)).toEqual([...GATES.map((g) => g.key), "rights"]);
    expect(PROPOSAL_GATES).toEqual(["business_goal", "insight", "guideline", "distinctive", "legal", "tech_spec", "kpi"]);
  });

  it("fails the usage-rights gate on an asset whose rights ran out", () => {
    const rights = [
      { name: "hero.jpg", ok: true, reason: null },
      { name: "model.jpg", ok: false, reason: "model.jpg: the licence expired on 2026-11-01" },
    ];
    const gate = runGates({ ...ready, rights }, ["rights"]).find((g) => g.key === "rights")!;
    expect(gate).toMatchObject({ passed: false, detail: "model.jpg: the licence expired on 2026-11-01" });
    expect(runGates({ ...ready, rights: rights.slice(0, 1) }, ["rights"]).find((g) => g.key === "rights")!.passed).toBe(true);
  });

  it("holds a judgement gate until the review agent scored it on these versions and a person confirmed", () => {
    const gate = (j: Partial<Record<"insight", Judgement>>, names: Record<string, string> = {}) =>
      runGates({ ...ready, judgements: j, kpis, names }, ["insight"]).find((g) => g.key === "insight")!;
    expect(gate({})).toMatchObject({ passed: false, kind: "judgement", judgement: { state: "ask" } });
    const scored: Judgement = { gate: "insight", heads, score: 8, passed: true, reason: "rests on the saver insight", taskId: "t-1", confirmedBy: null, confirmedPassed: null, confirmNote: null };
    expect(gate({ insight: scored })).toMatchObject({ passed: false, judgement: { state: "confirm", score: 8, agentPassed: true } });
    expect(gate({ insight: { ...scored, heads: ["v-kv-1"] } })).toMatchObject({ passed: false, judgement: { state: "ask" } });
    const confirmed = gate({ insight: { ...scored, confirmedBy: "m-cd", confirmedPassed: true } }, { "m-cd": "Hoa" });
    expect(confirmed).toMatchObject({ passed: true, judgement: { state: "done" } });
    expect(confirmed.detail).toContain("confirmed by Hoa");
    const overruled = gate({ insight: { ...scored, confirmedBy: "m-cd", confirmedPassed: false, confirmNote: "the insight is generic" } }, { "m-cd": "Hoa" });
    expect(overruled).toMatchObject({ passed: false, judgement: { state: "done" } });
    expect(overruled.detail).toContain("overruled by Hoa (the insight is generic)");
  });

  it("reads the KPI gate from the IMC plan's KPIs", () => {
    const kpi = (k: Kpi[] | null) => runGates({ ...ready, kpis: k }, ["kpi"]).find((g) => g.key === "kpi")!;
    expect(kpi(null)).toMatchObject({ passed: false, detail: "no KPI in the campaign's IMC plan" });
    expect(kpi([])).toMatchObject({ passed: false, detail: "no KPI in the campaign's IMC plan" });
    expect(kpi(kpis).detail).toBe("not judged yet: ask the review agent");
    const task = judgeTask({ gates: ["kpi", "legal"], brief: "Spring savings", deliverables: clean, formats: ["kv"], kpis });
    expect(task).toContain("- Accounts opened: 5000 accounts (social)");
    expect(task).toContain("- kpi: Built for the KPIs");
    expect(task).toContain("- legal: Legal and copyright clear");
  });

  it("takes the review agent's score with a reason for every gate asked, passing at 7", () => {
    const answer = { gates: [{ gate: "kpi", score: 7, reason: "aims at accounts opened" }, { gate: "legal", score: 6.4, reason: "a claim lacks its source" }] };
    expect(checkJudgements(answer, ["kpi", "legal"])).toEqual([
      { gate: "kpi", score: 7, passed: true, reason: "aims at accounts opened" },
      { gate: "legal", score: 6, passed: false, reason: "a claim lacks its source" },
    ]);
    expect(checkJudgements(answer, ["kpi", "insight"])).toBeNull();
    expect(checkJudgements({ gates: [{ gate: "kpi", score: 7, reason: "" }] }, ["kpi"])).toBeNull();
    expect(checkJudgements({ gates: [{ gate: "kpi", score: 11, reason: "x" }] }, ["kpi"])).toBeNull();
  });
});

describe("the Popplife preset", () => {
  it("turns the seven proposal gates on by default for its brand spaces", async () => {
    const preset = await loadPreset(path.join(process.cwd(), "presets", "popplife-msb"));
    expect(preset.brands.length).toBeGreaterThan(0);
    for (const b of preset.brands) {
      const config = resolveConfig(preset.review[b.slug] ?? null);
      expect(config.source.gates).toBe("space");
      for (const g of [...PROPOSAL_GATES, ...DEFAULT_GATES]) expect(config.gates).toContain(g);
    }
  });
});

describe("a request for changes at any level", () => {
  const tasks = [
    { key: "brief" },
    { key: "key-message" },
    { key: "copy" },
    { key: "design-brief-kv" },
    { key: "design-kv", format: "kv" },
    { key: "design-social", format: "social" },
    { key: "produce" },
  ];
  const pins = [{ format: "kv", version: 2, body: "The logo is\n too small" }];

  it("redoes the tasks that made the pinned formats, else every task that makes one", () => {
    expect(redoTasks(tasks, pins)).toEqual(["design-kv"]);
    expect(redoTasks(tasks, [{ format: "pr", version: 1, body: "typo" }])).toEqual(["copy"]);
    expect(redoTasks(tasks, [])).toEqual(["copy", "design-kv", "design-social"]);
    expect(redoTasks([{ key: "research" }, { key: "imc-plan" }], [])).toEqual(["imc-plan"]);
  });

  it("answers the crew's approval with redo, the note and the open pins", () => {
    const answer = redoAnswer(tasks, { level: "Legal", by: "Lan", note: "Add the rate's source.", pins });
    expect(answer).toEqual({
      approved: false,
      redo: ["design-kv"],
      note: "Legal (Lan) asked for changes: Add the rate's source.\nOpen pins:\n- kv v2: The logo is too small",
    });
    const long = redoNote({ level: "CMO", by: "Ha", note: "x".repeat(2500), pins });
    expect(long.length).toBe(2000);
  });
});
