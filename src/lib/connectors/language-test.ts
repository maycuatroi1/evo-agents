import type { HubCall } from "../dlp";
import { HubError } from "../hub";

// An admin's test call of a language model: a task run of the space's hub project that asks for the model by name,
// through the platform's provider accounts the project is bound to. The prompt reaches it inspected; the answer is
// read back by the task's id.

const DONE = ["done", "completed", "succeeded"];
const ENDED = ["failed", "cancelled", "canceled", "error", "lost"];

export async function startLanguageTest(hub: HubCall, project: string, model: string, prompt: string): Promise<{ handle: string } | { error: string }> {
  try {
    const res = await hub(`/v1/projects/${encodeURIComponent(project)}/task-runs`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ task: prompt, title: `Connector test: ${model}`, input: { model } }),
    });
    if (!res.ok) throw new HubError(res.status, `the hub refused the test run (${res.status})`);
    return { handle: String(((await res.json()) as { task_id: number | string }).task_id) };
  } catch (e) {
    return { error: e instanceof Error ? e.message : "the hub did not start the test run" };
  }
}

export type LanguageTestState = { state: "running" } | { state: "done"; text: string } | { state: "failed"; message: string };

export async function languageTestResult(hub: HubCall, project: string, taskId: string): Promise<LanguageTestState> {
  const res = await hub(`/v1/projects/${encodeURIComponent(project)}/task-runs/${encodeURIComponent(taskId)}`, { method: "GET" });
  if (res.status === 404) return { state: "failed", message: `task ${taskId} is gone` };
  if (!res.ok) throw new HubError(res.status, `the hub refused task ${taskId} (${res.status})`);
  const body = (await res.json()) as { state?: string; output?: string | null };
  const state = body.state ?? "running";
  if (ENDED.includes(state)) return { state: "failed", message: `task ${taskId} ${state}` };
  if (!DONE.includes(state)) return { state: "running" };
  return { state: "done", text: (body.output ?? "").slice(0, 4000) };
}
