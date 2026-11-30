import { describe, expect, it } from "vitest";

import { crewOrder, hasCrew, type RunCrew } from "./crew-model";

const row = (state: string, needs_person = false) => ({ state, needs_person });

describe("crew order", () => {
  it("puts a run that needs a person first, then failed, running and done", () => {
    const rows = [row("done"), row("running"), row("failed"), row("waiting", true), row("lost")];
    expect(crewOrder(rows).map((r) => r.state)).toEqual(["waiting", "failed", "lost", "running", "done"]);
  });

  it("keeps the given order among equal ranks", () => {
    const rows = [{ ...row("done"), id: 1 }, { ...row("done"), id: 2 }];
    expect(crewOrder(rows).map((r) => r.id)).toEqual([1, 2]);
  });
});

describe("crew presence", () => {
  const empty: RunCrew = { asked_by: null, asked: [], trace: null, orchestrator_threads: [] };
  it("shows nothing for a run with no relation", () => {
    expect(hasCrew(empty)).toBe(false);
  });
  it("shows a trace alone", () => {
    expect(hasCrew({ ...empty, trace: { id: 1, system: "s", project: "p", work_chat_id: null } })).toBe(true);
  });
});
