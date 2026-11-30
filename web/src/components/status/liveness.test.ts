import { describe, expect, it } from "vitest";

import { QUIET_MINUTES, runLiveness } from "./liveness";

const MINUTE = 60_000;
const started = "2026-11-30T09:00:00Z";
const at = (minutes: number) => Date.parse(started) + minutes * MINUTE;

describe("runLiveness", () => {
  it("No event for: a running run turns quiet after QUIET_MINUTES of silence and live again on its next event", () => {
    const run = { state: "running", started_at: started, last_event_at: started };
    expect(runLiveness(run, at(QUIET_MINUTES - 1))).toEqual({ kind: "live", since: at(0), next: at(QUIET_MINUTES) });
    const quiet = runLiveness(run, at(34) + 20_000);
    expect(quiet).toEqual({ kind: "quiet", since: at(0), ms: 34 * MINUTE + 20_000, next: at(35) });
    const spoke = { ...run, last_event_at: new Date(at(33)).toISOString() };
    expect(runLiveness(spoke, at(34))?.kind).toBe("live");
  });

  it("No event for: reads the start before the first event, and skips a background command and a run not at work", () => {
    expect(runLiveness({ state: "verifying", started_at: started, last_event_at: null }, at(40))?.kind).toBe("quiet");
    expect(runLiveness({ state: "running", started_at: started }, at(40), { background: true })).toBeNull();
    for (const state of ["queued", "waiting", "parked", "done", "failed"]) {
      expect(runLiveness({ state, started_at: started }, at(40))).toBeNull();
    }
  });
});
