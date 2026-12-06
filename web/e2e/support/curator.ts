import { call } from "../../src/lib/api/client";
import type { components } from "../../src/lib/api/schema";

import { createAgentByApi } from "./agents";
import { API_URL, STACK_URL } from "./env";
import { type Account, bearerClient, HubAdmin, machineToken, registration } from "./hub";
import { apiOf, type Memory, memoryFile, putMemory } from "./memories";
import { claimRun, type LiveWorker, liveWorker, reportState, REPO } from "./runs";
import { PROTOCOL_HEADER } from "./workers";

export type Charter = components["schemas"]["Charter"];
export type Proposal = components["schemas"]["Proposal"];

export const SESSION = "0199a3c1-0000-7000-8000-00000000e2e0";
export const BLOCKED = "Blocked: sleep 30 followed by tail is not allowed";

export const TITLES = {
  0: "Bring the README's install command up to date",
  1: "Fold the claim retries into one helper",
  2: "A wait helper instead of sleep and tail",
  3: "Retry the deploy when the registry answers 503",
} as const;

const two = (n: number) => String(n).padStart(2, "0");

export function windowAroundNow(): { start: string; end: string; timezone: string } {
  const hour = new Date().getUTCHours();
  return { start: `${two((hour + 22) % 24)}:00`, end: `${two((hour + 3) % 24)}:00`, timezone: "UTC" };
}

export function charterBody(extra: Record<string, unknown> = {}) {
  return {
    goals: [{ id: "night-shift", what: "Run the plans the owner approved while the owner sleeps." }],
    window: windowAroundNow(),
    night_budget_usd: 2,
    run_budget_usd: 0.5,
    run_max_turns: 40,
    run_minutes: 30,
    max_runs_per_night: 3,
    night_plans: [],
    max_decisions_per_day: 5,
    brief_at: "06:30",
    auto_merge: [0],
    protected_paths: ["deploy/**", ".github/workflows/**"],
    judge: { runtime: "codex", model: null, hidden_checks: ["python -m pytest -q tests/hidden"] },
    ...extra,
  };
}

async function stack<T>(path: string, body: unknown): Promise<T> {
  const response = await fetch(`${STACK_URL}${path}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!response.ok) throw new Error(`hub_stack ${path}: ${response.status} ${await response.text()}`);
  return (await response.json()) as T;
}

async function workerPost<T>(live: LiveWorker, path: string, body: unknown): Promise<T> {
  const response = await fetch(`${API_URL}${path}`, {
    method: "POST",
    headers: { "content-type": "application/json", authorization: `Bearer ${live.token}`, ...PROTOCOL_HEADER },
    body: JSON.stringify(body),
  });
  if (!response.ok) throw new Error(`POST ${path}: ${response.status} ${await response.text()}`);
  return (await response.json()) as T;
}

export async function reviewHeartbeat(live: LiveWorker, runs: number[] = []): Promise<void> {
  await workerPost(live, "/v1/worker/heartbeat", {
    runtimes: { "claude-code": { available: true, version: "2.1.289" }, codex: { available: false, reason: "not found on PATH" } },
    checkouts: { [`${live.project}/${REPO}`]: { path: `~/github/${REPO}`, branch: "main" } },
    free_slots: Math.max(live.worker.slots - runs.length, 0),
    runs,
    agent_version: "0.8.0",
    run_kinds: ["step", "plan", "review"],
  });
}

export async function dutyWorker(owner: Account, project: string, name: string): Promise<LiveWorker> {
  const live = await liveWorker(owner, project, name);
  await reviewHeartbeat(live);
  return live;
}

export async function ownDefaultPool(owner: Account, project: string): Promise<void> {
  await stack("/pools/owner", { agent: project, login: owner.login });
}

export async function writeCharter(owner: Account, project: string, extra: Record<string, unknown> = {}): Promise<Charter> {
  await ownDefaultPool(owner, project);
  const api = bearerClient(await machineToken(owner));
  return call(api.PUT("/v1/projects/{project}/curator/charter", { params: { path: { project } }, body: charterBody(extra) as never }));
}

export async function pushDigest(owner: Account, project: string): Promise<void> {
  const api = bearerClient(await machineToken(owner));
  await call(
    api.PUT("/v1/projects/{project}/digests/{session_id}", {
      params: { path: { project, session_id: SESSION } },
      body: {
        cwd: "/src/example-harness",
        messages: 12,
        model: "claude-opus-5-5",
        tools: [{ "gen_ai.tool.name": "Bash", calls: 40, errors: 6 }],
        bash: [{ program: "sleep", calls: 6, errors: 3 }],
        user_turns: ["fix the claim retries", "no, stop using sleep then tail"],
        commands: ["sleep 30", "tail -n 20 worker.log"],
        repeated_commands: [{ command: "pnpm test", n: 4 }],
        errors: [
          { "gen_ai.tool.name": "Bash", text: BLOCKED, n: 3 },
          { "gen_ai.tool.name": "Bash", text: "claim failed: the hub answered HTTP 503", n: 2 },
        ],
      } as never,
    }),
  );
}

const PASSES = 20;
const pause = () => new Promise((resolve) => setTimeout(resolve, 250));

export async function collect(): Promise<Record<string, number>> {
  return stack("/curator/collect", {});
}

export async function answerAs(owner: Account, project: string, id: number, action: "accept" | "defer" | "reject"): Promise<Proposal> {
  const api = bearerClient(await machineToken(owner));
  return call(api.POST("/v1/projects/{project}/curator/proposals/{proposal_id}/answer", { params: { path: { project, proposal_id: id } }, body: { action } }));
}

export async function fireNight(project: string): Promise<string[]> {
  for (let attempt = 1; ; attempt += 1) {
    const { outcomes } = await stack<{ outcomes: string[] }>("/curator/fire", { project });
    if (!outcomes.includes("locked") || attempt === PASSES) return outcomes;
    await pause();
  }
}

const DRAFT = {
  id: "curator-wait-helper",
  title: "A wait helper instead of sleep and tail",
  goal: "Agents wait on background work without a blocked command.",
  steps: [
    {
      id: 1,
      title: "Wait helper",
      repo: REPO,
      what: "A helper that waits on a file without sleep and tail.",
      verify: "pnpm test -- wait",
      acceptance: ["no session of the next week has a blocked sleep followed by tail"],
    },
  ],
};

export type Night = { live: LiveWorker; runId: number; findingId: number; proposals: Record<0 | 1 | 2 | 3, Proposal> };

export async function reviewNight(live: LiveWorker, { finish = true }: { finish?: boolean } = {}): Promise<Night> {
  let claimed: Awaited<ReturnType<typeof claimRun>> = null;
  for (let attempt = 1; claimed === null && attempt <= PASSES; attempt += 1) {
    if (attempt > 1) await pause();
    await collect();
    claimed = await claimRun(live);
  }
  if (!claimed) throw new Error("the night's review run was not queued for this worker");
  const runId = claimed.id;
  await reviewHeartbeat(live, [runId]);
  await reportState(live, runId, { state: "running", session_id: "3f2a9c1e-0000-4000-8000-0000000000aa" });
  const finding = await workerPost<{ id: number }>(live, `/v1/worker/runs/${runId}/findings`, {
    lens: "environment",
    severity: "high",
    title: "The harness blocks sleep followed by tail",
    body: "Three sessions this week waited on a log with `sleep 30` and `tail`, and the harness **blocked** each one.",
    evidence: [
      { kind: "session", session_id: SESSION, field: "errors", index: 0 },
      { kind: "run", run_id: runId, seq: 1 },
    ],
  });
  const propose = (body: Record<string, unknown>) =>
    workerPost<Proposal>(live, `/v1/worker/runs/${runId}/proposals`, { plan: DRAFT, ...body });
  const tier2 = await propose({
    lens: "environment",
    kind: "feature",
    title: TITLES[2],
    summary: "Add `wait_for` to the worker so agents stop blocking on **sleep then tail**.",
    paths: [{ repo: REPO, path: "src/wait.py" }],
    finding_ids: [finding.id],
    evidence: [{ kind: "code", repo: REPO, path: "src/worker.py", line: 42 }],
  });
  const tier0 = await propose({
    lens: "docs_drift",
    kind: "docs",
    title: TITLES[0],
    summary: "The README still says `pip install evo-ak==0.3`.",
    paths: [{ repo: REPO, path: "README.md" }],
    evidence: [{ kind: "run", run_id: runId, seq: 1 }],
  });
  const tier1 = await propose({
    lens: "tool_errors",
    kind: "refactor",
    title: TITLES[1],
    paths: [{ repo: REPO, path: "src/claim.py" }],
    evidence: [{ kind: "session", session_id: SESSION, field: "user_turns", index: 0 }],
  });
  const tier3 = await propose({
    lens: "security",
    kind: "fix",
    title: TITLES[3],
    paths: [{ repo: REPO, path: "deploy/prod.yaml" }],
    evidence: [{ kind: "session", session_id: SESSION, field: "errors", index: 1 }],
  });
  if (finish) {
    await reportState(live, runId, { state: "verifying" });
    await reportState(live, runId, { state: "done" });
  }
  return { live, runId, findingId: finding.id, proposals: { 0: tier0, 1: tier1, 2: tier2, 3: tier3 } };
}

export async function seedCurator(owner: Account, project: string, name: string): Promise<Night> {
  const live = await dutyWorker(owner, project, name);
  await writeCharter(owner, project);
  await pushDigest(owner, project);
  return reviewNight(live);
}

export const MERGED = "Claims retry on a 503 and back off twice as long each time.";

export type Promotion = { night: Night; handle: string; source: Memory; shared: Memory; proposal: Proposal };

export async function promotionNight(owner: Account, project: string, name: string, handle: string): Promise<Promotion> {
  const sinks = [...(registration().sinks ?? []), { id: "claude-code@anthropic", kind: "agent-session" as const, clearance: { level: "internal" } }];
  await new HubAdmin().registerProject(project, { sinks });
  const live = await dutyWorker(owner, project, name);
  await writeCharter(owner, project);
  await pushDigest(owner, project);
  await createAgentByApi(owner, project, { handle, name: "Scout" });
  const api = await apiOf(owner);
  const source = await putMemory(api, {
    project,
    agent: handle,
    name: "flaky-claims.md",
    body: memoryFile("Flaky claims", "what the claims do on a 503", "Claims retry on a 503."),
  });
  const shared = await putMemory(api, {
    project,
    name: "conventions.md",
    body: memoryFile("Conventions", "the project's conventions", "Keep the claims idempotent."),
  });
  const night = await reviewNight(live, { finish: false });
  const proposal = await workerPost<Proposal>(live, `/v1/worker/runs/${night.runId}/proposals`, {
    lens: "skills_memory",
    kind: "memory",
    title: `Promote what @${handle} learned about claims`,
    paths: [],
    evidence: [{ kind: "memory", memory_id: source.id, revision: source.revision }],
    plan: null,
    promotion: {
      target: { memory_id: shared.id, revision: shared.revision },
      body: memoryFile("Conventions", "the project's conventions", `Keep the claims idempotent.\n\n${MERGED}`),
    },
  });
  await reportState(live, night.runId, { state: "verifying" });
  await reportState(live, night.runId, { state: "done" });
  return { night, handle, source, shared, proposal };
}

export type Probe = components["schemas"]["Probe"];

export async function addProbe(owner: Account, project: string, proposal: number, task: string, verify: string): Promise<Probe> {
  const api = bearerClient(await machineToken(owner));
  return call(api.POST("/v1/projects/{project}/curator/probes", { params: { path: { project } }, body: { repo: REPO, task, verify, proposal_id: proposal } }));
}

export type ProbeWeekSeed = { ago: number; on: boolean[]; off: boolean[] };

export async function seedProbeWeeks(probe: number, weeks: ProbeWeekSeed[]): Promise<string[]> {
  const { weeks: written } = await stack<{ weeks: string[] }>("/probes/seed", { probe_id: probe, weeks });
  return written;
}
