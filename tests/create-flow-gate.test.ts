import { describe, expect, it } from "vitest";
import {
  ANGLE_CRITERIA,
  CREATE_STEPS,
  MAX_SCORE,
  PASS_MARK,
  SOPS,
  gateOf,
  scoreTotal,
  type StepKey,
} from "@/lib/create/flow";
import { PopPromptSchema } from "@/lib/presets/schema";

/** A full scorecard that adds up to `total`, spread over the seven criteria. */
function card(total: number) {
  const out: Record<string, number> = {};
  let left = total;
  ANGLE_CRITERIA.forEach((c, i) => {
    const rest = ANGLE_CRITERIA.length - i - 1;
    const v = Math.min(5, left - rest);
    out[c.key] = v;
    left -= v;
  });
  return out;
}

describe("the C.R.E.A.T.E flow", () => {
  it("has eight SOP flows over the six steps, in order", () => {
    expect(SOPS).toHaveLength(8);
    expect(CREATE_STEPS.map((s) => s.key)).toEqual(["context", "research", "empathy", "angle", "translate", "execute"]);
    for (const s of SOPS) expect(s.formats.length).toBeGreaterThan(0);
  });
  it("only takes P.O.P prompts filed under one of the seven SOPs", () => {
    const base = { slug: "p", purpose: "a", organizationContext: "b", promptDetail: "c" };
    expect(PopPromptSchema.safeParse({ ...base, sop: "key-visual" }).success).toBe(true);
    expect(PopPromptSchema.safeParse({ ...base, sop: "not-a-sop" }).success).toBe(false);
  });
});

describe("the Angle scorecard", () => {
  it("scores seven criteria out of 35", () => {
    expect(ANGLE_CRITERIA).toHaveLength(7);
    expect(MAX_SCORE).toBe(35);
    expect(scoreTotal(card(35))).toBe(35);
    expect(scoreTotal(card(7))).toBe(7);
  });
  it("gives no total for an incomplete or out-of-range card", () => {
    const partial: Record<string, number> = card(30);
    delete partial.insight;
    expect(scoreTotal(partial)).toBeNull();
    expect(scoreTotal({ ...card(30), insight: 6 })).toBeNull();
    expect(scoreTotal({ ...card(30), insight: 0 })).toBeNull();
    expect(scoreTotal({ ...card(30), insight: 2.5 })).toBeNull();
    expect(scoreTotal({ ...card(30), insight: "5" })).toBeNull();
    expect(scoreTotal(null)).toBeNull();
  });
});

describe("the 28/35 lock", () => {
  it("locks Translate and Execute at 27 and opens them at 28", () => {
    expect(PASS_MARK).toBe(28);
    const at27 = scoreTotal(card(27));
    const at28 = scoreTotal(card(28));
    expect(at27).toBe(27);
    expect(at28).toBe(28);
    for (const step of ["translate", "execute"] as StepKey[]) {
      expect(gateOf(step, at27, true)).toMatchObject({ locked: true, reason: expect.stringContaining("27/35") });
      expect(gateOf(step, at28, true)).toEqual({ locked: false });
      expect(gateOf(step, 35, true)).toEqual({ locked: false });
    }
  });
  it("keeps them locked before the angle is scored", () => {
    expect(gateOf("translate", null, true)).toMatchObject({ locked: true });
    expect(gateOf("execute", null, true)).toMatchObject({ locked: true });
  });
  it("never locks the thinking steps", () => {
    for (const step of ["context", "research", "empathy", "angle"] as StepKey[]) {
      expect(gateOf(step, null, true)).toEqual({ locked: false });
      expect(gateOf(step, 7, true)).toEqual({ locked: false });
    }
  });
});
