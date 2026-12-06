import { call } from "../../src/lib/api/client";
import type { components } from "../../src/lib/api/schema";

import { CANVAS_SLUG, METRIC, pushConversions, seedCanvas } from "./canvas";
import { STACK_URL } from "./env";
import { type Account, bearerClient, machineToken } from "./hub";
import { putPolicy } from "./merge-queue";
import { enableSrs, enableTasks, importSample } from "./srs";
import { createTaskByApi } from "./tasks";

export type LoopSeed = { items: Record<string, number>; merges: Record<string, number>; proposals?: number[]; run?: number };
export type GoalWrite = components["schemas"]["ProjectGoalWrite"];

export const RELEASED_PLAN = "northwind-one-tap";
export const PROPOSED = ["Shops reorder from a list of their last orders", "A reminder on the day a shop usually reorders"] as const;
export const HELD_PLAN = "northwind-reorder";
export const GOAL = { statement: "Shops check out in one tap", metric: { key: METRIC, aggregate: "mean", window_days: 30, comparator: ">=", target: 0.6 }, canvas: CANVAS_SLUG, status: "active" } satisfies GoalWrite;
export const LATE_GOAL = { statement: "Shops reorder every week", deadline: "2026-01-31", status: "active" } satisfies GoalWrite;

export function goalsPath(project: string, code = ""): string {
  return `/p/${project}/goals${code ? `/${code}` : ""}`;
}

export function loopPath(project: string, rest = ""): string {
  return `/p/${project}/loop${rest}`;
}

export function itemPath(project: string, id: number): string {
  return loopPath(project, `/items/${id}`);
}

export function decidePath(project: string): string {
  return `/p/${project}/decide`;
}

export async function putGoal(account: Account, project: string, ref: string, body: GoalWrite) {
  const api = bearerClient(await machineToken(account));
  return call(api.PUT("/v1/projects/{project}/goals/{ref}", { params: { path: { project, ref } }, body }));
}

export async function putPlan(account: Account, project: string, id: string, goal: string, problems: string[] = [], ifRevision?: number) {
  const api = bearerClient(await machineToken(account));
  const steps = [{ id: 1, title: "Change api", repo: "api", what: "the change in api", status: "done" }];
  const body = { id, goal, ...(problems.length > 0 ? { problems } : {}), repos: [{ repo: "api" }], steps };
  const put = { body, ...(ifRevision ? { if_revision: ifRevision } : {}) };
  return call(api.PUT("/v1/projects/{project}/plans/{plan_id}", { params: { path: { project, plan_id: id } }, body: put }));
}

export async function seedLoopProject(owner: Account, project: string): Promise<void> {
  await seedCanvas(owner, project);
  await pushConversions(owner, project);
  await enableSrs(owner, project);
  await importSample(owner, project);
  await enableTasks(owner, project);
  await createTaskByApi(owner, project, { title: "Place an order", status: "todo" });
  await putPlan(owner, project, RELEASED_PLAN, "Shops check out in one tap.");
  await putPlan(owner, project, HELD_PLAN, "Shops reorder with one button.");
  await putGoal(owner, project, "G-1", GOAL);
  await putGoal(owner, project, "G-2", LATE_GOAL);
  await putPolicy(owner, project, { loop: { enabled: true } }, "the Loop works toward G-1");
}

export async function seedLoop(
  project: string,
  { tripped = false, problem = null, proposals = false }: { tripped?: boolean; problem?: string | null; proposals?: boolean } = {},
): Promise<LoopSeed> {
  const response = await fetch(`${STACK_URL}/loop/seed`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ project, released: RELEASED_PLAN, held: HELD_PLAN, tripped, problem, proposals }),
  });
  if (!response.ok) throw new Error(`hub_stack /loop/seed: ${response.status} ${await response.text()}`);
  return (await response.json()) as LoopSeed;
}
