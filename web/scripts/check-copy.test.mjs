import { describe, expect, it } from "vitest";

import { checkCopy, compareCopyBaselines, copyKeys, isCopyKey } from "../eslint/copy.mjs";

// The rule on explanatory copy of eslint/copy.mjs, which scripts/check-copy.mjs runs in `pnpm lint`.
const messages = {
  runs: { title: "Runs", emptyHint: "Start one with evo-agents hub run.", tokenHint: "Shown once.", lead: "Runs." },
  settings: { descriptionPlaceholder: "Describe it", saveLabel: "Save" },
};

describe("copy baseline", () => {
  it("reads description, hint, intro and the like from the words of a key", () => {
    expect(["emptyHint", "description", "introAdvice", "subtitle", "helpText"].every(isCopyKey)).toBe(true);
    expect(["title", "saveLabel", "hinterland", "leader"].some(isCopyKey)).toBe(false);
    expect(copyKeys(messages)).toEqual([
      "runs.emptyHint",
      "runs.lead",
      "runs.tokenHint",
      "settings.descriptionPlaceholder",
    ]);
  });

  it("refuses copy the baseline does not list and keeps what carries a fact", () => {
    const baseline = {
      frozen: ["runs.emptyHint", "runs.lead", "settings.descriptionPlaceholder"],
      carries: { "runs.tokenHint": { kind: "consequence", why: "the token is shown once" } },
    };
    expect(checkCopy(messages, baseline)).toEqual([]);
    const [added, ...rest] = checkCopy(messages, { ...baseline, carries: {} });
    expect(rest).toEqual([]);
    expect(added).toContain("runs.tokenHint is explanatory copy");
    const vague = { ...baseline, carries: { "runs.tokenHint": { kind: "helpful", why: "" } } };
    expect(checkCopy(messages, vague)).toEqual([expect.stringContaining("carries.runs.tokenHint needs a kind")]);
    const stale = { ...baseline, frozen: [...baseline.frozen, "runs.gone"] };
    expect(checkCopy(messages, stale)).toEqual([expect.stringContaining("runs.gone names no copy")]);
  });

  it("lets the frozen list shrink against main and never grow", () => {
    const main = { frozen: ["a.hint", "b.hint"], carries: {} };
    expect(compareCopyBaselines(main, { frozen: ["a.hint"], carries: {} })).toEqual([]);
    expect(compareCopyBaselines(main, { frozen: ["a.hint", "c.hint"], carries: {} })).toEqual([
      expect.stringContaining("c.hint is not in the baseline on main"),
    ]);
  });
});
