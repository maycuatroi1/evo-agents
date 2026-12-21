import { createHash } from "node:crypto";

import { expect, type Locator, type Page } from "@playwright/test";

import { type ApiClient, call } from "../../src/lib/api/client";
import type { components } from "../../src/lib/api/schema";

import { API_URL, STACK_URL } from "./env";
import {
  type Account,
  bearerClient,
  HubAdmin,
  machineToken,
  type Repo,
} from "./hub";
import { HOST, PROTOCOL_HEADER } from "./workers";

export type Run = components["schemas"]["Run"];
export type Worker = components["schemas"]["Worker"];

export const RUN_PLAN = "rollout";
export const READY_STEPS = ["2", "4"];
export const WAITING_STEP = "3";
export const DONE_STEP = "1";
export const STEP_TITLES: Record<string, string> = {
  "1": "Run model and protocol",
  "2": "Queue with dispatch and claim",
  "3": "Worker daemon",
  "4": "Runs page on the web",
  "5": "Release notes",
};

export const REPO = "api";

export function runPlanBody(id = RUN_PLAN) {
  const step = (key: number, extra: Record<string, unknown>) => ({
    id: key,
    title: STEP_TITLES[String(key)],
    repo: REPO,
    what: `Do step ${key}.`,
    verify: "pnpm test",
    ...extra,
  });
  return {
    id,
    title: "Worker fleet rollout",
    goal: "Run plan steps on workers.",
    repos: [{ repo: REPO, branch: "feat/fleet-rollout", status: "pending" }],
    steps: [
      step(1, { status: "done", evidence: "api@abc1234: 40 tests pass" }),
      step(2, { status: "pending", depends_on: [1] }),
      step(3, { status: "pending", depends_on: [2] }),
      step(4, { status: "pending" }),
      step(5, { status: "in_progress" }),
    ],
  };
}

export async function seedRunPlan(
  writer: Account,
  project: string,
  id = RUN_PLAN,
): Promise<void> {
  const api = bearerClient(await machineToken(writer));
  await call(
    api.PUT("/v1/projects/{project}/plans/{plan_id}", {
      params: { path: { project, plan_id: id } },
      body: { body: runPlanBody(id), area: "active" },
    }),
  );
}

export type LiveWorker = { worker: Worker; token: string; project: string };

export async function liveWorker(
  account: Account,
  project: string,
  name: string,
  slots = 1,
  {
    terminal = false,
    report = {},
    agent = project,
  }: { terminal?: boolean; report?: MachineReport; agent?: string | null } = {},
): Promise<LiveWorker> {
  const api = bearerClient(await machineToken(account));
  const credential = await call(
    api.POST("/v1/workers", {
      body: {
        ...HOST,
        hostname: `${name}.local`,
        name,
        projects: [project],
        slots,
        labels: [],
        allow_web_terminal: terminal,
      },
    }),
  );
  const live = { worker: credential.worker, token: credential.token, project };
  await workerHeartbeat(live, [], report);
  if (agent !== null) await joinAgentPool(live, agent);
  return live;
}

export async function joinAgentPool(
  live: LiveWorker,
  handle: string,
): Promise<void> {
  const response = await fetch(`${STACK_URL}/workers/pool`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ worker_id: live.worker.id, agent: handle }),
  });
  if (!response.ok)
    throw new Error(
      `hub_stack /workers/pool: ${response.status} ${await response.text()}`,
    );
  await workerCall(live, "/v1/worker/doctor", { findings: [] });
}

async function workerCall(
  live: LiveWorker,
  path: string,
  body: unknown,
): Promise<unknown> {
  const response = await fetch(`${API_URL}${path}`, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      authorization: `Bearer ${live.token}`,
      ...PROTOCOL_HEADER,
    },
    body: JSON.stringify(body),
  });
  if (!response.ok)
    throw new Error(
      `POST ${path}: ${response.status} ${await response.text()}`,
    );
  return response.json();
}

export type MachineReport = {
  repos?: string[];
  models?: string[] | null;
  browser?: boolean;
  health?: components["schemas"]["HealthReport"];
  machine?: string;
};

const BROWSER_REPORT = {
  chromium: "153.0.8010.12",
  display: "headless",
  max: 2,
  sandbox: true,
};

export async function workerHeartbeat(
  live: LiveWorker,
  runs: number[] = [],
  report: MachineReport = {},
): Promise<void> {
  const repos = report.repos ?? [REPO];
  await workerCall(live, "/v1/worker/heartbeat", {
    runtimes: {
      "claude-code": {
        available: true,
        version: "2.1.289",
        ...(report.models ? { models: report.models } : {}),
      },
      codex: { available: false, reason: "not found on PATH" },
    },
    checkouts: Object.fromEntries(
      repos.map((repo) => [
        `${live.project}/${repo}`,
        { path: `~/github/${repo}`, branch: "main" },
      ]),
    ),
    free_slots: Math.max(live.worker.slots - runs.length, 0),
    runs,
    ...(report.health ? { health: report.health } : {}),
    ...(report.machine ? { machine: report.machine } : {}),
    ...(report.browser
      ? {
          features: ["browser"],
          browser: BROWSER_REPORT,
          run_kinds: ["step", "plan", "browser"],
        }
      : {}),
  });
}

export type Credentials = components["schemas"]["Credentials"];

export async function leaseCredentials(
  live: LiveWorker,
  runId: number,
): Promise<Credentials> {
  return (await workerCall(
    live,
    `/v1/worker/runs/${runId}/credentials`,
    {},
  )) as Credentials;
}

export async function claimRun(
  live: LiveWorker,
): Promise<{ id: number } | null> {
  const answer = (await workerCall(live, "/v1/worker/claim", {
    wait_s: 0,
  })) as { run: { id: number } | null };
  return answer.run;
}

export async function reportState(
  live: LiveWorker,
  runId: number,
  report: Record<string, unknown>,
): Promise<Run> {
  return (await workerCall(
    live,
    `/v1/worker/runs/${runId}/state`,
    report,
  )) as Run;
}

export async function dispatch(
  account: Account,
  project: string,
  steps: string[],
  extra: Record<string, unknown> = {},
): Promise<Run[]> {
  const api: ApiClient = bearerClient(await machineToken(account));
  return call(
    api.POST("/v1/projects/{project}/runs", {
      params: { path: { project } },
      body: {
        plan_id: RUN_PLAN,
        steps,
        runtime: "any",
        mode: "headless",
        approval: "review",
        timeout_min: 60,
        browser: false,
        identities: [],
        as_me: false,
        ...extra,
      },
    }),
  );
}

export async function runsOf(
  account: Account,
  project: string,
): Promise<Run[]> {
  const api = bearerClient(await machineToken(account));
  const list = await call(
    api.GET("/v1/projects/{project}/runs", {
      params: { path: { project }, query: { limit: 200 } },
    }),
  );
  return list.runs;
}

export function runRow(page: Page, id: number, table = "runs-table") {
  return page
    .locator("#main")
    .getByTestId(table)
    .locator("tbody tr")
    .filter({ has: page.locator(`[data-run-id="${id}"]`) });
}

export async function startRun(
  live: LiveWorker,
  runId: number,
  sessionId = "3f2a9c1e-0000-4000-8000-000000000001",
): Promise<Run> {
  await workerHeartbeat(live, [runId]);
  return reportState(live, runId, { state: "running", session_id: sessionId });
}

export const COMMIT = "7c1e9a2f3b4c5d6e7f8091a2b3c4d5e6f7081920";

export async function runToReview(
  live: LiveWorker,
  runId: number,
): Promise<Run> {
  await reportState(live, runId, { state: "verifying" });
  return reportState(live, runId, {
    state: "review",
    commit_sha: COMMIT,
    diffstat: { files: 2, insertions: 12, deletions: 3 },
    verify: [{ command: "pnpm test", exit_code: 0, duration_ms: 1400 }],
    usage: { input_tokens: 41200, output_tokens: 6800 },
    summary: "Added the queue with dispatch and claim.",
  });
}

export type WorkerEvent = {
  kind: string;
  body: Record<string, unknown>;
  at?: string;
};

export async function sendEvents(
  live: LiveWorker,
  runId: number,
  events: WorkerEvent[],
): Promise<number> {
  const path = `/v1/worker/runs/${runId}/events`;
  let { ack_seq: seq } = (await workerCall(live, path, { events: [] })) as {
    ack_seq: number;
  };
  for (let start = 0; start < events.length; start += 500) {
    const batch = events.slice(start, start + 500).map((event) => ({
      seq: ++seq,
      at: event.at ?? new Date().toISOString(),
      kind: event.kind,
      body: event.body,
    }));
    const answer = (await workerCall(live, path, { events: batch })) as {
      ack_seq: number;
    };
    seq = answer.ack_seq;
  }
  return seq;
}

export function say(text: string): WorkerEvent {
  return { kind: "agent_message_chunk", body: { text } };
}

export function tool(title: string, command: string): WorkerEvent {
  return {
    kind: "tool_call",
    body: {
      toolCallId: `call-${command.length}`,
      title,
      rawInput: { command },
      status: "in_progress",
    },
  };
}

export async function workerInbox(
  live: LiveWorker,
  runId: number,
): Promise<{ id: number; text: string; sent_by: string }[]> {
  const answer = (await workerCall(
    live,
    `/v1/worker/runs/${runId}/inbox`,
    {},
  )) as { messages: { id: number; text: string; sent_by: string }[] };
  return answer.messages;
}

export async function runControl(
  live: LiveWorker,
  runId: number,
): Promise<Record<string, unknown>> {
  const answer = (await workerCall(live, "/v1/worker/heartbeat", {
    runtimes: { "claude-code": { available: true, version: "2.1.289" } },
    checkouts: {
      [`${live.project}/${REPO}`]: { path: `~/github/${REPO}`, branch: "main" },
    },
    free_slots: 0,
    runs: [runId],
  })) as { runs: Record<string, unknown>[] };
  return answer.runs.find((run) => run.id === runId) ?? {};
}

export async function uploadDiff(
  live: LiveWorker,
  runId: number,
  text: string,
): Promise<string> {
  const data = Buffer.from(text, "utf8");
  const sha256 = createHash("sha256").update(data).digest("hex");
  const asked = (await workerCall(live, `/v1/worker/runs/${runId}/uploads`, {
    items: [{ sha256, size: data.length, kind: "run-diff" }],
  })) as { uploads: { upload_id: string; url: string }[] };
  for (const ticket of asked.uploads) {
    const put = await fetch(ticket.url, {
      method: "PUT",
      body: new Uint8Array(data),
      headers: { "content-type": "application/octet-stream" },
    });
    if (!put.ok) throw new Error(`PUT to the presigned URL: ${put.status}`);
  }
  if (asked.uploads.length) {
    await workerCall(live, `/v1/worker/runs/${runId}/blobs`, {
      upload_ids: asked.uploads.map((ticket) => ticket.upload_id),
    });
  }
  return sha256;
}

export async function runOf(
  account: Account,
  project: string,
  id: number,
): Promise<Run> {
  const api = bearerClient(await machineToken(account));
  return call(
    api.GET("/v1/projects/{project}/runs/{run_id}", {
      params: { path: { project, run_id: id } },
    }),
  );
}

export async function eventsOf(account: Account, project: string, id: number) {
  const api = bearerClient(await machineToken(account));
  return call(
    api.GET("/v1/projects/{project}/runs/{run_id}/events", {
      params: { path: { project, run_id: id }, query: { limit: 1000 } },
    }),
  );
}

export function runPath(project: string, id: number): string {
  return `/p/${project}/runs/${id}`;
}

export const PLAN_RUN_PLAN = "fleet";
export const HARNESS_REPO = "harness";
const HARNESS_LISTING: Repo = {
  name: HARNESS_REPO,
  origin: "https://github.com/example-org/harness",
  default_branch: "main",
  path: HARNESS_REPO,
};
export const PLAN_RUN_BRANCH = "feat/plan-runs";
export const PLAN_RUN_TITLES: Record<string, string> = {
  "1": "Plan run model",
  "2": "Run plan dialog",
  "3": "Checkpoint: deploy to staging",
  "4": "Update the use-case catalog",
};
export const MODELS = ["claude-opus-4-1", "claude-sonnet-4-5"];

export function planRunBody(
  id = PLAN_RUN_PLAN,
  { allDone = false }: { allDone?: boolean } = {},
) {
  const step = (key: number, repo: string, extra: Record<string, unknown>) => ({
    id: key,
    title: PLAN_RUN_TITLES[String(key)],
    repo,
    what: `Do step ${key}.`,
    verify: "pnpm test",
    ...(allDone ? { status: "done", evidence: `step ${key} verified` } : {}),
    ...extra,
  });
  return {
    id,
    title: "Plan runs on the web",
    goal: "Run a whole plan on one worker.",
    repos: [
      { repo: REPO, branch: PLAN_RUN_BRANCH, status: "in_progress" },
      { repo: HARNESS_REPO, branch: "main", status: "pending" },
    ],
    steps: [
      step(1, REPO, { status: "done", evidence: "api@abc1234: 40 tests pass" }),
      step(2, REPO, { status: allDone ? "done" : "pending", depends_on: [1] }),
      step(3, REPO, { status: allDone ? "done" : "pending", depends_on: [2] }),
      step(4, HARNESS_REPO, {
        status: allDone ? "done" : "pending",
        depends_on: [3],
      }),
    ],
  };
}

const admin = new HubAdmin();

export async function seedPlanRunPlan(
  writer: Account,
  project: string,
  id = PLAN_RUN_PLAN,
  options: { allDone?: boolean } = {},
): Promise<void> {
  await admin.addRepo(project, HARNESS_LISTING);
  const api = bearerClient(await machineToken(writer));
  await call(
    api.PUT("/v1/projects/{project}/plans/{plan_id}", {
      params: { path: { project, plan_id: id } },
      body: { body: planRunBody(id, options), area: "active" },
    }),
  );
}

export const LONG_PLAN_RUN_PLAN = "fleet-long";

export async function seedLongPlanRunPlan(
  writer: Account,
  project: string,
): Promise<void> {
  await admin.addRepo(project, HARNESS_LISTING);
  const body = planRunBody(LONG_PLAN_RUN_PLAN);
  const more = Array.from({ length: 7 }, (_, index) => {
    const key = body.steps.length + index + 1;
    return {
      id: key,
      title: `Follow-up ${key}`,
      repo: REPO,
      what: `Do step ${key}.`,
      verify: "pnpm test",
      status: "pending",
      depends_on: [key - 1],
    };
  });
  const api = bearerClient(await machineToken(writer));
  await call(
    api.PUT("/v1/projects/{project}/plans/{plan_id}", {
      params: { path: { project, plan_id: LONG_PLAN_RUN_PLAN } },
      body: {
        body: { ...body, steps: [...body.steps, ...more] },
        area: "active",
      },
    }),
  );
}

export function planRunWorker(
  account: Account,
  project: string,
  name: string,
  { terminal = false, browser = false }: { terminal?: boolean; browser?: boolean } = {},
): Promise<LiveWorker> {
  return liveWorker(account, project, name, 1, {
    terminal,
    report: { repos: [REPO, HARNESS_REPO], models: MODELS, ...(browser ? { browser } : {}) },
  });
}

export async function dispatchPlan(
  account: Account,
  project: string,
  extra: Record<string, unknown> = {},
): Promise<Run> {
  const api: ApiClient = bearerClient(await machineToken(account));
  return call(
    api.POST("/v1/projects/{project}/plan-runs", {
      params: { path: { project } },
      body: {
        plan_id: PLAN_RUN_PLAN,
        runtime: "any",
        mode: "headless",
        timeout_h: 4,
        ...extra,
      } as components["schemas"]["PlanRunDispatch"],
    }),
  );
}

export async function reportStep(
  live: LiveWorker,
  runId: number,
  key: string,
  status: "in_progress" | "pending",
  repo = REPO,
): Promise<void> {
  await workerCall(live, `/v1/worker/runs/${runId}/steps/${key}`, {
    status,
    repo,
  });
}

export type DecisionAsk = {
  category?: string;
  step_key?: string | null;
  context?: string | null;
  options?: { key: string; label: string; description?: string }[];
  recommended?: string | null;
  recommended_reason?: string | null;
  reversible?: boolean | null;
  undo?: string | null;
  evidence?: string[];
  output_ids?: number[];
  credential_request?: {
    env_var?: string | null;
    secret_name?: string | null;
    hub_account?: boolean;
  };
};

export async function askDecision(
  live: LiveWorker,
  runId: number,
  question: string,
  step = "3",
  ask: DecisionAsk = {},
): Promise<number> {
  const decision = (await workerCall(
    live,
    `/v1/worker/runs/${runId}/decisions`,
    {
      category: "scope",
      question,
      context: "The checkpoint deploys **staging**.",
      options: [
        { key: "deploy", label: "Deploy to staging now" },
        { key: "wait", label: "Wait until tomorrow" },
      ],
      recommended: "deploy",
      recommended_reason: "Staging is idle tonight.",
      reversible: false,
      owner_only: "product_scope",
      step_key: step,
      ...ask,
    },
  )) as { id: number };
  return decision.id;
}

export async function askLogin(
  live: LiveWorker,
  runId: number,
  identity: string,
  url: string,
): Promise<number> {
  const asked = (await workerCall(live, `/v1/worker/runs/${runId}/browser-login`, {
    identity,
    url,
    reason: "the session expired",
  })) as { decision_id: number };
  return asked.decision_id;
}

export async function askWait(
  live: LiveWorker,
  runId: number,
  wait: {
    reason: string;
    until?: string;
    on?: string;
    contains?: Record<string, unknown>;
    step_key?: string;
  },
): Promise<number> {
  const decision = (await workerCall(
    live,
    `/v1/worker/runs/${runId}/waits`,
    wait,
  )) as { id: number };
  return decision.id;
}

export async function planRunUnderway(
  owner: Account,
  project: string,
  name: string,
  {
    waiting = false,
    dispatch = {},
    terminal = false,
    browser = false,
  }: {
    waiting?: boolean;
    dispatch?: Record<string, unknown>;
    terminal?: boolean;
    browser?: boolean;
  } = {},
): Promise<{ live: LiveWorker; run: Run; decision: number | null }> {
  const live = await planRunWorker(owner, project, name, { terminal, browser });
  const run = await dispatchPlan(owner, project, {
    runtime: "claude-code",
    model: MODELS[1],
    ...dispatch,
  });
  const claimed = await claimRun(live);
  if (claimed?.id !== run.id)
    throw new Error(
      `the worker claimed ${claimed?.id ?? "nothing"}, not plan run #${run.id}`,
    );
  await workerHeartbeat(live, [run.id], {
    repos: [REPO, HARNESS_REPO],
    models: MODELS,
  });
  await reportState(live, run.id, {
    state: "running",
    session_id: "3f2a9c1e-0000-4000-8000-0000000000aa",
  });
  await reportStep(live, run.id, "2", "in_progress");
  let decision: number | null = null;
  if (waiting) {
    decision = await askDecision(
      live,
      run.id,
      "Deploy the plan-runs build to staging now?",
    );
    await reportState(live, run.id, { state: "waiting" });
  }
  return { live, run: await runOf(owner, project, run.id), decision };
}

export type NoticeIn = {
  kind:
    | "push_default_branch"
    | "merge_default_branch"
    | "plan_finished"
    | "run_failed";
  title: string;
  body?: string;
  repo?: string;
  branch?: string;
  commits?: string[];
};

export async function sendNotice(
  live: LiveWorker,
  runId: number,
  notice: NoticeIn,
): Promise<number> {
  const answer = (await workerCall(
    live,
    `/v1/worker/runs/${runId}/notices`,
    notice,
  )) as { id: number };
  return answer.id;
}

export async function notificationCount(
  account: Account,
): Promise<components["schemas"]["NotificationCount"]> {
  const api = bearerClient(await machineToken(account));
  return call(api.GET("/v1/me/notifications/count"));
}

export async function answerByApi(
  account: Account,
  project: string,
  decision: number,
  body: { option?: string; text?: string },
): Promise<number> {
  const token = await machineToken(account);
  const response = await fetch(
    `${API_URL}/v1/projects/${project}/decisions/${decision}/answer`,
    {
      method: "POST",
      headers: {
        "content-type": "application/json",
        authorization: `Bearer ${token}`,
      },
      body: JSON.stringify(body),
    },
  );
  return response.status;
}

export async function decisionOf(
  account: Account,
  project: string,
  decision: number,
) {
  const api = bearerClient(await machineToken(account));
  return call(
    api.GET("/v1/projects/{project}/decisions/{decision_id}", {
      params: { path: { project, decision_id: decision } },
    }),
  );
}

async function openToggle(toggle: Locator): Promise<void> {
  await expect(async () => {
    if ((await toggle.getAttribute("aria-expanded")) !== "true")
      await toggle.click();
    await expect(toggle).toHaveAttribute("aria-expanded", "true", {
      timeout: 1_000,
    });
  }).toPass();
}

export async function openRunDetails(
  page: Page,
  { all = false }: { all?: boolean } = {},
): Promise<void> {
  const main = page.locator("#main");
  await openToggle(main.getByTestId("run-details-open"));
  if (all) await openToggle(main.getByTestId("run-details-toggle"));
}

export async function openPlanStepFolds(scope: Locator): Promise<void> {
  const steps = scope.getByTestId("run-plan-steps");
  await expect(steps.getByTestId("run-plan-steps-count")).toBeVisible();
  for (const testId of [
    "run-plan-steps-done-toggle",
    "run-plan-steps-todo-toggle",
  ]) {
    const fold = steps.getByTestId(testId);
    if ((await fold.count()) > 0) await openToggle(fold);
  }
}

export async function chooseRunAction(
  page: Page,
  testId: string,
): Promise<void> {
  const trigger = page.locator("#main").getByTestId("run-actions-menu");
  const item = page.getByTestId(testId);
  await expect(async () => {
    if ((await trigger.getAttribute("aria-expanded")) !== "true")
      await trigger.click();
    await item.click({ timeout: 1_000 });
  }).toPass();
}
