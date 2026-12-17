import { describe, expect, it } from "vitest";

import { blockers, criteriaOf, decisionOf, INITIAL_STATE, reduce } from "./delivery-model";

const statuses = (state = INITIAL_STATE) => Object.fromEntries(criteriaOf(state).map(({ id, status }) => [id, status]));

describe("the delivery try-out", () => {
  it("starts with every criterion checked or waived and nothing blocking", () => {
    expect(statuses()).toEqual({ free: "passed", fee: "passed", gift: "waived" });
    expect(blockers(INITIAL_STATE)).toEqual([]);
    expect(decisionOf(INITIAL_STATE)).toBe("accepted");
  });

  it("marks the reworded criterion unchecked although the 50 USD evidence is still passed", () => {
    const state = reduce(INITIAL_STATE, { type: "change" });
    const free = criteriaOf(state).find(({ id }) => id === "free")!;
    expect(free.status).toBe("unchecked");
    expect(free.evidence).toEqual([{ version: 1, amount: 50, result: "passed" }]);
    expect(blockers(state)).toEqual(["free"]);
    expect(decisionOf(state)).toBe("recheck");
  });

  it("keeps the result of a criterion that only moved and keeps a waiver apart from a pass", () => {
    const state = reduce(INITIAL_STATE, { type: "change" });
    expect(criteriaOf(state).map(({ id }) => id)).toEqual(["fee", "free", "gift"]);
    expect(statuses(state)).toMatchObject({ fee: "passed", gift: "waived" });
  });

  it("passes the 40 USD edge case and releases the handoff", () => {
    const state = reduce(reduce(INITIAL_STATE, { type: "change" }), { type: "edge", result: "passed" });
    expect(statuses(state).free).toBe("passed");
    expect(blockers(state)).toEqual([]);
    expect(decisionOf(state)).toBe("ready");
  });

  it("fails the 40 USD edge case and still blocks the handoff", () => {
    const state = reduce(reduce(INITIAL_STATE, { type: "change" }), { type: "edge", result: "failed" });
    expect(statuses(state).free).toBe("failed");
    expect(blockers(state)).toEqual(["free"]);
    expect(decisionOf(state)).toBe("blocked");
  });

  it("ignores an edge result before the change and clears it when the change is made again", () => {
    expect(reduce(INITIAL_STATE, { type: "edge", result: "passed" })).toEqual(INITIAL_STATE);
    const tried = reduce(reduce(INITIAL_STATE, { type: "change" }), { type: "edge", result: "passed" });
    expect(statuses(reduce(tried, { type: "change" })).free).toBe("unchecked");
  });

  it("resets to the first state", () => {
    const tried = reduce(reduce(INITIAL_STATE, { type: "change" }), { type: "edge", result: "failed" });
    expect(reduce(tried, { type: "reset" })).toEqual(INITIAL_STATE);
  });
});
