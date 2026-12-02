export { FALLBACK_REASONS, answerLine, answeredText, type AnsweredBy, type FallbackReason } from "./answered";

import { handleOf } from "../crew/profiles";
import { CURATOR_DEFAULT, ROLE_DEFAULTS, type CrewRole } from "../crew/roles";
import { dispatchInspected, type HubCall } from "../dlp";
import { HubError } from "../hub";
import type { AnsweredBy, FallbackReason } from "./answered";

// A model's answer through the hub, with the rule reader kept as the fallback. Four parts of the app answer this way
// (the crew's proposals on the Flow canvas, the crew's chat on the Video screen, the Graph agent's answer and the
// Curator's grouping of what repeats): the task goes through the space's DLP policy, then runs as a task run of the
// space's hub project under the profile of the crew agent (or the Curator) that answers, and its output's last JSON
// object is checked against the part's schema before anything of it reaches a canvas or a timeline. When the space
// has no hub project, or the policy blocks the task, or the hub refuses, fails, runs past the deadline or answers
// what the schema refuses, the rule reader answers instead, and the answer says which path it took and why.

/** The profile a part's task runs under: a crew role of the space, or its Curator. */
export type Answerer = CrewRole | "curator";

export const profileOf = (spaceSlug: string, who: Answerer) => handleOf(spaceSlug, who === "curator" ? CURATOR_DEFAULT.slug : ROLE_DEFAULTS[who].slug);

/** How long a part waits for its task run before the rule reader answers: MODEL_ANSWER_TIMEOUT_MS, 90 s when unset. A
 * run through the worker takes some tens of seconds. */
export const answerTimeoutMs = () => {
  const n = Number(process.env.MODEL_ANSWER_TIMEOUT_MS);
  return Number.isFinite(n) && n >= 1000 ? Math.min(n, 300_000) : 90_000;
};

export interface ModelAsk<T> {
  /** The hub as the signed-in person, and the space's hub project; either null means the rules answer. */
  hub: HubCall | null;
  project: string | null;
  spaceSlug: string;
  who: Answerer;
  title: string;
  /** The whole task, schema instructions included: all of it goes through the DLP inspection. */
  task: string;
  input?: Record<string, unknown>;
  /** The output's JSON checked against the part's schema: the value to apply, or null when it does not hold. */
  check: (json: unknown) => T | null;
  /** Called once the task run started, so the screen can show that the crew is answering. */
  onStart?: (taskId: string) => void | Promise<void>;
  timeoutMs?: number;
  pollMs?: number;
  /** For tests: the clock and the wait between polls. */
  now?: () => number;
  sleep?: (ms: number) => Promise<void>;
}

export type ModelResult<T> = { ok: true; value: T; by: Extract<AnsweredBy, { path: "model" }> } | { ok: false; by: Extract<AnsweredBy, { path: "rules" }> };

const DONE = ["done", "completed", "succeeded"];
const ENDED = ["failed", "cancelled", "canceled", "error", "lost"];
const wait = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));

/** Ask the model through a task run of the space's hub project and check its answer. Never throws. */
export async function askModel<T>(a: ModelAsk<T>): Promise<ModelResult<T>> {
  const rules = (reason: FallbackReason, detail?: string): ModelResult<T> => ({ ok: false, by: { path: "rules", reason, ...(detail ? { detail: detail.slice(0, 300) } : {}) } });
  if (!a.hub || !a.project) return rules("no_project");
  const hub = a.hub;
  const project = a.project;
  const now = a.now ?? Date.now;
  const sleep = a.sleep ?? wait;
  const started = now();
  const deadline = started + (a.timeoutMs ?? answerTimeoutMs());
  const p = encodeURIComponent(project);
  let taskId: string;
  try {
    const out = await dispatchInspected(hub, project, a.task, async (cleared) => {
      const run = (profile: string | null) =>
        hub(`/v1/projects/${p}/task-runs`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ task: cleared, title: a.title, input: a.input ?? {}, ...(profile ? { profile } : {}) }),
        });
      // The space's own profile answers; a project whose crew was not synced yet runs it under its default profile.
      let res = await run(profileOf(a.spaceSlug, a.who));
      if (res.status === 404) res = await run(null);
      if (!res.ok) throw new HubError(res.status, `the hub refused the task run (${res.status})`);
      return (await res.json()) as { task_id: number | string };
    });
    if (out.status === "blocked") return rules("blocked", "blocked by the DLP policy");
    taskId = String(out.result.task_id);
  } catch (e) {
    return rules("failed", e instanceof Error ? e.message : "the hub did not start the task run");
  }
  try {
    await a.onStart?.(taskId);
  } catch {
    // showing progress never stops the answer
  }
  for (;;) {
    if (now() >= deadline) return rules("timeout", `task ${taskId} gave no answer in time`);
    await sleep(a.pollMs ?? 1500);
    let body: { state?: string; output?: string | null };
    try {
      const res = await hub(`/v1/projects/${p}/task-runs/${encodeURIComponent(taskId)}`, { method: "GET" });
      if (res.status === 404) return rules("failed", `task ${taskId} is gone`);
      if (!res.ok) continue;
      body = (await res.json()) as typeof body;
    } catch {
      continue;
    }
    const state = body.state ?? "running";
    if (ENDED.includes(state)) return rules("failed", `task ${taskId} ${state}`);
    if (!DONE.includes(state)) continue;
    const json = lastJson(body.output);
    if (json === undefined) return rules("invalid", `task ${taskId} answered no JSON`);
    let value: T | null;
    try {
      value = a.check(json);
    } catch {
      value = null;
    }
    if (value === null) return rules("invalid", `task ${taskId} answered what the schema refuses`);
    return { ok: true, value, by: { path: "model", taskId, ms: now() - started } };
  }
}

/** The model's answer when it holds, the rule reader's otherwise, and who answered. */
export async function answerWith<T>(a: ModelAsk<T>, fallback: () => T | Promise<T>): Promise<{ value: T; by: AnsweredBy }> {
  const out = await askModel(a);
  if (out.ok) return { value: out.value, by: out.by };
  return { value: await fallback(), by: out.by };
}

/** The last JSON object or array of a model's output: a fenced ```json block, or the last balanced top-level value.
 * Undefined when there is none. */
export function lastJson(output: string | null | undefined): unknown {
  const text = output ?? "";
  const fenced = [...text.matchAll(/```(?:json)?\s*\n([\s\S]*?)```/g)];
  for (const m of fenced.reverse()) {
    try {
      return JSON.parse(m[1]!) as unknown;
    } catch {
      // try the next one
    }
  }
  const spans: [number, number][] = [];
  let depth = 0;
  let start = -1;
  let inString = false;
  let escaped = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i]!;
    if (inString) {
      if (escaped) escaped = false;
      else if (c === "\\") escaped = true;
      else if (c === '"') inString = false;
      continue;
    }
    if (c === '"' && depth > 0) inString = true;
    else if (c === "{" || c === "[") {
      if (depth === 0) start = i;
      depth += 1;
    } else if ((c === "}" || c === "]") && depth > 0) {
      depth -= 1;
      if (depth === 0) spans.push([start, i + 1]);
    }
  }
  for (const [s, e] of spans.reverse()) {
    try {
      return JSON.parse(text.slice(s, e)) as unknown;
    } catch {
      // not JSON: the previous one
    }
  }
  return undefined;
}
