import { call } from "../../src/lib/api/client";

import { type Account, bearerClient, machineToken, uniqueName } from "./hub";
import { claimRun, dispatch, type LiveWorker, liveWorker, REPO, reportState, RUN_PLAN, type Run, workerHeartbeat } from "./runs";

export const MONITOR_STEPS = 14;

export function monitorPlanBody(steps = MONITOR_STEPS) {
  return {
    id: RUN_PLAN,
    title: "Monitor fixtures",
    goal: "Fill the grid.",
    repos: [{ repo: REPO, branch: "feat/fleet-rollout", status: "pending" }],
    steps: Array.from({ length: steps }, (_, index) => ({
      id: index + 1,
      title: `Monitor step ${index + 1}`,
      repo: REPO,
      what: `Do step ${index + 1}.`,
      verify: "pnpm test",
      status: "pending",
    })),
  };
}

export async function seedMonitorPlan(owner: Account, project: string, steps = MONITOR_STEPS): Promise<void> {
  const api = bearerClient(await machineToken(owner));
  await call(
    api.PUT("/v1/projects/{project}/plans/{plan_id}", {
      params: { path: { project, plan_id: RUN_PLAN } },
      body: { body: monitorPlanBody(steps), area: "active" },
    }),
  );
}

async function takeRuns(owner: Account, project: string, keys: string[], name: string): Promise<{ live: LiveWorker; runs: Run[] }> {
  const live = await liveWorker(owner, project, name, keys.length);
  const runs = await dispatch(owner, project, keys);
  for (let index = 0; index < runs.length; index += 1) {
    const claimed = await claimRun(live);
    if (!claimed) throw new Error(`the worker claimed nothing after ${index} of ${runs.length} runs`);
  }
  return { live, runs };
}

export async function runningRuns(owner: Account, project: string, keys: string[], name = uniqueName("monitor")): Promise<{ live: LiveWorker; runs: Run[] }> {
  const taken = await takeRuns(owner, project, keys, name);
  await workerHeartbeat(taken.live, taken.runs.map((run) => run.id));
  for (const run of taken.runs) await reportState(taken.live, run.id, { state: "running", session_id: `3f2a9c1e-0000-4000-8000-${String(run.id).padStart(12, "0")}` });
  return taken;
}
