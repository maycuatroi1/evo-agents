import { call } from "../../src/lib/api/client";
import type { components } from "../../src/lib/api/schema";

import { STACK_URL } from "./env";
import { type Account, bearerClient, type HubAdmin, machineToken } from "./hub";

export type PolicyWritten = components["schemas"]["PolicyWritten"];
export type MergeSeed = { requests: Record<string, number>; sample: number; answered: number };

export const REPO = "shop";
export const OTHER = "billing";
export const GITHUB_REPO = "api";

export async function gitlabRepos(admin: HubAdmin, project: string): Promise<void> {
  for (const name of [REPO, OTHER]) {
    await admin.addRepo(project, { name, origin: `https://gitlab.example.org/northwind/${name}`, default_branch: "main", path: name });
  }
}

export async function putPolicy(account: Account, project: string, policy: Record<string, unknown>, note: string | null = null): Promise<PolicyWritten> {
  const api = bearerClient(await machineToken(account));
  return call(api.PUT("/v1/projects/{project}/policy", { params: { path: { project } }, body: { policy, note } }));
}

export async function seedPolicy(account: Account, project: string): Promise<void> {
  await putPolicy(account, project, { repos: { [REPO]: { mode: "auto" } } }, "shop joins the queue");
  await putPolicy(
    account,
    project,
    { repos: { [REPO]: { mode: "auto", prod_release: "manual", jobs: { uat_check: "uat-check" } } }, breaker: { reverts_in_a_row: 3 } },
    "release shop by hand",
  );
}

export async function seedMergeQueue(project: string, { admin, notify }: { admin?: string; notify?: string } = {}): Promise<MergeSeed> {
  const response = await fetch(`${STACK_URL}/merge-queue/seed`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ project, repo: REPO, other: OTHER, admin, notify }),
  });
  if (!response.ok) throw new Error(`hub_stack /merge-queue/seed: ${response.status} ${await response.text()}`);
  return (await response.json()) as MergeSeed;
}

export function mergeQueuePath(project: string, rest = ""): string {
  return `/p/${project}/merge-queue${rest}`;
}
