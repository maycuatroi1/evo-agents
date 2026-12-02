import { describe, expect, it } from "vitest";
import { checkBrain } from "@/lib/brain/check";
import { PASS_MARK } from "@/lib/create/flow";
import { allPassed, DEFAULT_GATES, GATES, runGates, type GateInput } from "@/lib/review/gates";
import { cachedInspection, missingReason, textHash } from "@/lib/review/dlp-check";
import { campaignStatus, sign, signoffState, type Signature } from "@/lib/review/signoff";

const brain = {
  banned: [{ term: "best bank", reason: "unsubstantiated superlative" }],
  standards: [{ code: "cta", label: "Names its call to action", kind: "requires" as const, value: "apply now" }],
};
const clean = "Open a Lumen account in minutes: apply now.";

const ready: GateInput = {
  filledSteps: ["context", "research", "empathy", "angle", "execute"],
  angleTotal: PASS_MARK,
  brain: checkBrain(clean, brain),
  dlp: { mode: "block", blocked: false, text: clean, findings: [] },
  formatsNeeded: ["kv", "social"],
  formatsDelivered: ["kv", "social"],
  openPins: 0,
};

const failing = (i: Partial<GateInput>) =>
  runGates({ ...ready, ...i })
    .filter((g) => !g.passed)
    .map((g) => g.key);

describe("the seven quality gates", () => {
  it("are seven, on by default with the usage-rights gate, and all pass on a ready campaign", () => {
    expect(GATES).toHaveLength(7);
    expect(DEFAULT_GATES).toEqual([...GATES.map((g) => g.key), "rights"]);
    expect(runGates(ready).map((g) => g.key)).toEqual(DEFAULT_GATES);
    expect(allPassed(runGates(ready))).toBe(true);
  });

  it("each fails on its own condition", () => {
    expect(failing({ filledSteps: ["context"] })).toEqual(["brief"]);
    expect(failing({ angleTotal: PASS_MARK - 1 })).toEqual(["angle"]);
    expect(failing({ angleTotal: null })).toEqual(["angle"]);
    expect(failing({ brain: checkBrain("The best bank: apply now", brain) })).toEqual(["banned"]);
    expect(failing({ brain: checkBrain("Open an account today", brain) })).toEqual(["leadership"]);
    expect(failing({ dlp: { mode: "block", blocked: true, text: "", findings: [{ kind: "email", count: 2 }] } as never })).toEqual(["dlp"]);
    expect(failing({ formatsDelivered: ["kv"] })).toEqual(["formats"]);
    expect(failing({ openPins: 2 })).toEqual(["proofing"]);
    expect(failing({ rights: [{ name: "hero.jpg", ok: false, reason: "hero.jpg: the licence expired on 2026-10-01" }] })).toEqual(["rights"]);
  });

  it("fail closed when the brain or the DLP inspection is missing", () => {
    expect(failing({ brain: null, dlp: null })).toEqual(["banned", "leadership", "dlp"]);
  });
});

const heads = ["v-kv-2", "v-social-1"];
const lead = { id: "m-lead", role: "team_lead" as const };
const cd = { id: "m-cd", role: "creative_director" as const };
const cmo = { id: "m-cmo", role: "cmo" as const };

function signAll(history: Signature[], who: { id: string; role: "team_lead" | "creative_director" | "cmo" }, h = heads) {
  const out = sign(signoffState(history, h), who, "approved", h, true);
  if (!out.ok) throw new Error(out.error);
  return [...history, out.signature];
}

describe("the three-level sign-off, the default chain", () => {
  it("goes Team lead, then Creative Director, then CMO", () => {
    let h: Signature[] = [];
    expect(signoffState(h, heads)).toMatchObject({ status: "open", round: 1, next: "team_lead" });
    h = signAll(h, lead);
    expect(signoffState(h, heads).next).toBe("creative_director");
    h = signAll(h, cd);
    expect(signoffState(h, heads).next).toBe("cmo");
    h = signAll(h, cmo);
    expect(signoffState(h, heads)).toMatchObject({ status: "approved", round: 1 });
    expect(h.map((s) => s.tier)).toEqual(["team_lead", "creative_director", "cmo"]);
    // The last level's approval approves the campaign, whatever the level is called.
    expect(h.map((s) => s.final)).toEqual([false, false, true]);
  });

  it("refuses a level above the signer's role and a second level by the same person", () => {
    const member = sign(signoffState([], heads), { id: "m-x", role: "member" }, "approved", heads, true);
    expect(member).toMatchObject({ ok: false, status: 403 });
    const h = signAll([], cd);
    expect(sign(signoffState(h, heads), cd, "approved", heads, true)).toMatchObject({ ok: false, status: 403 });
    const early = sign(signoffState([], heads), lead, "approved", heads, true);
    expect(early.ok && early.signature.tier).toBe("team_lead");
  });

  it("refuses an approval while a gate fails, and a return without a reason", () => {
    expect(sign(signoffState([], heads), lead, "approved", heads, false)).toMatchObject({ ok: false, status: 409 });
    expect(sign(signoffState([], heads), lead, "changes_requested", heads, false)).toMatchObject({ ok: false, status: 409 });
    expect(sign(signoffState([], heads), lead, "changes_requested", heads, false, "fix the headline").ok).toBe(true);
  });

  it("stays returned until a new version, which opens the next round at the team lead", () => {
    let h = signAll([], lead);
    const back = sign(signoffState(h, heads), cd, "changes_requested", heads, true, "tone is off");
    if (!back.ok) throw new Error(back.error);
    h = [...h, back.signature];
    expect(signoffState(h, heads)).toMatchObject({ status: "returned", reason: "tone is off" });
    expect(sign(signoffState(h, heads), cmo, "approved", heads, true)).toMatchObject({ ok: false, status: 409 });
    const next = ["v-kv-3", "v-social-1"];
    expect(signoffState(h, next)).toMatchObject({ status: "open", round: 2, next: "team_lead", signed: [] });
  });

  it("restarts a round whose versions changed before it ended", () => {
    const h = signAll(signAll([], lead), cd);
    expect(signoffState(h, ["v-kv-3", "v-social-1"])).toMatchObject({ round: 2, next: "team_lead" });
  });
});

describe("the campaign status follows the sign-off of its live versions", () => {
  const approvedRound: Signature[] = (["team_lead", "creative_director", "cmo"] as const).map((tier, i) => ({
    round: 1,
    tier,
    decision: "approved",
    actorId: `m${i}`,
    heads: ["v1"],
  }));

  it("is approved, returned or in review as the round stands", () => {
    expect(campaignStatus(signoffState(approvedRound, ["v1"]), "in_review")).toBe("approved");
    expect(campaignStatus(signoffState(approvedRound.slice(0, 1), ["v1"]), "draft")).toBe("in_review");
    const returned: Signature[] = [{ round: 1, tier: "team_lead", decision: "changes_requested", actorId: "m0", heads: ["v1"], note: "tone" }];
    expect(campaignStatus(signoffState(returned, ["v1"]), "in_review")).toBe("returned");
  });

  it("goes back to review when a new version opens a new round of an approved or returned campaign", () => {
    expect(campaignStatus(signoffState(approvedRound, ["v2"]), "approved")).toBe("in_review");
    expect(campaignStatus(signoffState([], ["v1"]), "returned")).toBe("in_review");
    expect(campaignStatus(signoffState([], ["v1"]), "draft")).toBe("draft");
  });
});

describe("the kept DLP inspection", () => {
  const inspection = { mode: "redact" as const, blocked: false, text: "", findings: [] };
  const check = { hash: textHash("Open an account"), inspection, at: "2026-11-23T00:00:00Z" };

  it("is read back while the text is the same, and dropped once it changes", () => {
    expect(cachedInspection(check, "Open an account")).toBe(inspection);
    expect(cachedInspection(check, "Open an account today")).toBeNull();
    expect(cachedInspection(null, "Open an account")).toBeNull();
  });

  it("names why the gate has none, and the gate fails closed with that reason", () => {
    expect(missingReason(null, false)).toMatch(/no hub project/);
    expect(missingReason(null, true)).toBe("not checked yet: run the check");
    expect(missingReason(check, true)).toMatch(/changed since the last check/);
    const gate = runGates({ ...ready, dlp: null, dlpMissing: "not checked yet: run the check" }).find((g) => g.key === "dlp")!;
    expect(gate).toMatchObject({ passed: false, detail: "not checked yet: run the check" });
  });
});
