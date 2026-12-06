import { call } from "../../src/lib/api/client";
import type { components } from "../../src/lib/api/schema";

import { STACK_URL } from "./env";
import type { Account } from "./hub";
import { apiOf } from "./memories";
import { registerWorker } from "./workers";

export type ReleaseStatus = components["schemas"]["ReleaseStatus"];

export const RED_TEST = "tests/hub/test_paths.py::test_a_written_file_ends_lines_in_lf[windows]";
export const WORKFLOW_URL = "https://github.com/example-org/api/actions/runs/7001";

export type SeededRelease = { published: number; closed: number; cycle: number; cut: number; fix: number | null };

async function stack<T>(path: string, body: unknown): Promise<T> {
  const response = await fetch(`${STACK_URL}${path}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!response.ok) throw new Error(`hub_stack ${path}: ${response.status} ${await response.text()}`);
  return (await response.json()) as T;
}

export async function setSchedule(owner: Account, project: string): Promise<ReleaseStatus> {
  const api = await apiOf(owner);
  return call(api.PUT("/v1/projects/{project}/releases/schedule", { params: { path: { project } }, body: {} }));
}

export async function seedRelease(owner: Account, project: string, { stopped = false }: { stopped?: boolean } = {}): Promise<SeededRelease> {
  await setSchedule(owner, project);
  const worker = await registerWorker(owner, { name: `${project}-release`, projects: [project] });
  return stack<SeededRelease>("/releases/seed", { project, worker_id: worker.id, stopped });
}
