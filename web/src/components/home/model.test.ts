import { describe, expect, it } from "vitest";

import {
  canRerun,
  decisionOfRun,
  decisionsForYou,
  hasWork,
  HOME_IDLE_MS,
  HOME_LIVE_MS,
  homeRefreshInterval,
  lastFailed,
  oldestQueued,
  type Overview,
  type OverviewDecision,
  type OverviewRun,
  ranFor,
  runningRuns,
  runPlace,
  waitOfRun,
} from "./model";

function run(
  id: number,
  state: OverviewRun["state"],
  extra: Partial<OverviewRun> = {},
): OverviewRun {
  return {
    id,
    kind: "step",
    project: "demo",
    plan_id: "rollout",
    plan_title: "Worker fleet rollout",
    step_key: "2",
    title: "Queue with dispatch and claim",
    state,
    dispatched_by: "octo",
    worker_id: 1,
    worker: "mini",
    runtime: "claude-code",
    model: null,
    steps_total: null,
    steps_done: null,
    run_seconds: 0,
    queued_at: "2026-10-07T01:00:00Z",
    started_at: "2026-10-07T01:01:00Z",
    finished_at: null,
    error: null,
    ...extra,
  };
}

function decision(
  id: number,
  yours: boolean,
  extra: Partial<OverviewDecision> = {},
): OverviewDecision {
  return {
    id,
    project: "demo",
    run_id: 12,
    run_state: "waiting",
    plan_id: "fleet",
    plan_title: "Plan runs on the web",
    step_key: "3",
    category: "deploy",
    question: "Deploy to staging now?",
    owner: yours ? "octo" : "hubot",
    asked_of: yours ? "octo" : "hubot",
    yours,
    asks_you: yours && extra.category !== "wait",
    asked_at: "2026-10-07T01:00:00Z",
    parks_at: "2026-10-08T01:00:00Z",
    ...extra,
  };
}

const QUIET: Overview = {
  counts: {
    waiting_on_you: 0,
    running: 0,
    queued: 0,
    done_7d: 0,
    failed_7d: 0,
    lost_7d: 0,
  },
  done_by_day: [],
  active_runs: [],
  recent_runs: [],
  open_decisions: [],
  author_waiting: [],
  projects: [],
};

describe("Home's refresh", () => {
  it("asks every 5 seconds while a run is in flight or a decision is open, every 30 otherwise", () => {
    expect(homeRefreshInterval({ state: {} })).toBe(HOME_IDLE_MS);
    expect(homeRefreshInterval({ state: { data: QUIET } })).toBe(HOME_IDLE_MS);
    expect(
      homeRefreshInterval({
        state: { data: { ...QUIET, active_runs: [run(1, "queued")] } },
      }),
    ).toBe(HOME_LIVE_MS);
    expect(
      homeRefreshInterval({
        state: { data: { ...QUIET, open_decisions: [decision(7, false)] } },
      }),
    ).toBe(HOME_LIVE_MS);
    expect(hasWork({ ...QUIET, counts: { ...QUIET.counts, running: 1 } })).toBe(
      true,
    );
    const ended: Overview = {
      ...QUIET,
      recent_runs: [run(3, "done")],
      counts: { ...QUIET.counts, done_7d: 4 },
    };
    expect(hasWork(ended)).toBe(false);
  });
});

describe("what Home names", () => {
  it("lists only the decisions the visitor may answer in Needs you, in the API's order", () => {
    const overview = {
      open_decisions: [
        decision(7, true),
        decision(9, true),
        decision(8, false),
      ],
    };
    expect(decisionsForYou(overview).map((item) => item.id)).toEqual([7, 9]);
    expect(decisionOfRun(overview, { id: 12, project: "demo" })?.id).toBe(7);
    expect(decisionOfRun(overview, { id: 12, project: "other" })).toBeNull();
  });

  it("waiting on something: Needs you leaves out a wait, which asks nobody, and In flight names it", () => {
    const wait = decision(11, true, {
      run_id: 14,
      run_state: "parked",
      category: "wait",
      question: "The deploy has to finish first.",
    });
    const overview = {
      open_decisions: [
        decision(7, true),
        wait,
        decision(13, true, { run_id: 15, category: "wait" }),
        decision(16, true, { run_id: 15 }),
      ],
    };
    expect(decisionsForYou(overview).map((item) => item.id)).toEqual([7, 16]);
    expect(waitOfRun(overview, { id: 14, project: "demo" })?.id).toBe(11);
    expect(waitOfRun(overview, { id: 15, project: "demo" })).toBeNull();
    expect(waitOfRun(overview, { id: 12, project: "demo" })).toBeNull();
  });

  it("finds the runs at work, the queued run that waited longest and the last failure", () => {
    const active = [
      run(5, "running"),
      run(4, "verifying"),
      run(3, "waiting"),
      run(2, "queued"),
      run(1, "queued"),
    ];
    expect(runningRuns({ active_runs: active }).map((item) => item.id)).toEqual(
      [5, 4],
    );
    expect(oldestQueued({ active_runs: active })?.id).toBe(1);
    expect(oldestQueued({ active_runs: [run(5, "running")] })).toBeNull();
    const recent = [
      run(9, "done"),
      run(8, "failed", { error: "no result file" }),
      run(7, "failed"),
    ];
    const week = { done_by_day: [{ day: "2026-10-01", done: 0 }], counts: { failed_7d: 2 } };
    expect(lastFailed({ recent_runs: recent, ...week })?.id).toBe(8);
    expect(lastFailed({ recent_runs: [run(9, "done")], ...week })).toBeNull();
    const older = [run(6, "failed", { finished_at: "2026-09-20T00:00:00Z" })];
    expect(lastFailed({ recent_runs: older, ...week })).toBeNull();
    expect(lastFailed({ recent_runs: recent, done_by_day: week.done_by_day, counts: { failed_7d: 0 } })).toBeNull();
  });

  it("places a local run on its machine and any other run on its worker", () => {
    expect(runPlace(run(1, "running", { kind: "local", machine: "laptop", worker: null }))).toBe("laptop");
    expect(runPlace(run(2, "running", { kind: "local", machine: null, worker: null }))).toBeNull();
    expect(runPlace(run(3, "running"))).toBe("mini");
  });

  it("says how long a run ran, ticking while it runs", () => {
    expect(ranFor(run(1, "running"), Date.parse("2026-10-07T01:13:00Z"))).toBe(
      12 * 60_000,
    );
    expect(ranFor(run(1, "running"), null)).toBeNull();
    expect(
      ranFor(run(1, "done", { finished_at: "2026-10-07T01:09:12Z" }), null),
    ).toBe(8 * 60_000 + 12_000);
    expect(
      ranFor(run(1, "queued", { started_at: null }), Date.now()),
    ).toBeNull();
  });
});

describe("Rerun on Home", () => {
  const projects = [
    { name: "demo", role: "writer" },
    { name: "docs", role: "reader" },
  ];

  it("is offered on the visitor's own failed or lost run of one step, where they write", () => {
    expect(canRerun(run(1, "failed"), "octo", projects)).toBe(true);
    expect(canRerun(run(1, "lost"), "octo", projects)).toBe(true);
    expect(
      canRerun(run(1, "failed"), "octo", [{ name: "demo", role: "admin" }]),
    ).toBe(true);
  });

  it("is not offered on someone else's run, a reader's, a plan run, or a run that ended well or was cancelled", () => {
    expect(canRerun(run(1, "failed"), "hubot", projects)).toBe(false);
    expect(canRerun(run(1, "failed"), null, projects)).toBe(false);
    expect(
      canRerun(run(1, "failed", { project: "docs" }), "octo", projects),
    ).toBe(false);
    expect(
      canRerun(
        run(1, "failed", { kind: "plan", step_key: null }),
        "octo",
        projects,
      ),
    ).toBe(false);
    expect(canRerun(run(1, "done"), "octo", projects)).toBe(false);
    expect(canRerun(run(1, "cancelled"), "octo", projects)).toBe(false);
  });
});
