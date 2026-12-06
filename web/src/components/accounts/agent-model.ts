import { envVarProblem } from "@/lib/secret-rules";

import type { AgentAccount, AgentAccountChange, AgentAccountWrite } from "./agent-queries";
import { MAX_SECRET_BYTES, SECRET_NAME } from "./login-queries";
import { MAX_PRIORITY, MAX_WEIGHT } from "./queries";

export type AgentAccountForm = {
  name: string;
  envVar: string;
  workers: string[];
  expires: string;
  weight: string;
  priority: string;
};

export type AgentField = keyof AgentAccountForm | "value";

export type AgentProblem =
  | "nameRequired"
  | "nameInvalid"
  | "nameTaken"
  | "envVarRequired"
  | "envVarInvalid"
  | "envVarDenied"
  | "valueRequired"
  | "valueTooLong"
  | "workersRequired"
  | "expiresInvalid"
  | "expiresPast"
  | "whole"
  | "range";

export type AgentProblems = Partial<Record<AgentField, AgentProblem>>;

const DAY = /^\d{4}-\d{2}-\d{2}$/;

export function utcDayOf(at: string): string {
  return new Date(at).toISOString().slice(0, 10);
}

export function endOf(day: string): string | null | undefined {
  if (!day) return null;
  if (!DAY.test(day)) return undefined;
  const at = new Date(`${day}T00:00:00Z`);
  if (Number.isNaN(at.getTime()) || at.toISOString().slice(0, 10) !== day) return undefined;
  return at.toISOString();
}

export function emptyAgentForm(): AgentAccountForm {
  return { name: "", envVar: "", workers: [], expires: "", weight: "1", priority: "0" };
}

export function agentFormOf(account: AgentAccount): AgentAccountForm {
  return {
    name: account.name,
    envVar: account.env_var,
    workers: [...account.workers],
    expires: account.expires_at ? utcDayOf(account.expires_at) : "",
    weight: String(account.weight),
    priority: String(account.priority),
  };
}

export function offeredWorkers(
  workers: readonly { name: string; owner: string; status: string; shared: boolean; projects: string[] }[],
  me: string | undefined,
  project: string,
  current: readonly string[] = [],
): string[] {
  const usable = workers
    .filter((worker) => worker.status !== "revoked" && (worker.owner === me || worker.shared) && worker.projects.includes(project))
    .map((worker) => worker.name);
  return [...new Set([...usable, ...current])].sort((a, b) => a.localeCompare(b));
}

export function valueProblem(value: string): AgentProblem | null {
  const trimmed = value.trim();
  if (!trimmed) return "valueRequired";
  if (new TextEncoder().encode(trimmed).length > MAX_SECRET_BYTES) return "valueTooLong";
  return null;
}

function endProblem(day: string, now: number, unchanged?: string): AgentProblem | null {
  if (day && day === unchanged) return null;
  const end = endOf(day);
  if (end === undefined) return "expiresInvalid";
  if (end !== null && Date.parse(end) <= now) return "expiresPast";
  return null;
}

function wholeProblem(text: string, max: number): AgentProblem | null {
  if (!/^\d+$/.test(text.trim())) return "whole";
  const value = Number(text.trim());
  return value > max ? "range" : null;
}

function collect(entries: [AgentField, AgentProblem | null][]): AgentProblems {
  return Object.fromEntries(entries.filter(([, problem]) => problem !== null));
}

export function addProblems(form: AgentAccountForm, value: string, taken: readonly string[], now: number): AgentProblems {
  const name = !form.name ? "nameRequired" : !SECRET_NAME.test(form.name) ? "nameInvalid" : taken.includes(form.name) ? "nameTaken" : null;
  return collect([
    ["name", name],
    ["envVar", envVarProblem(form.envVar.trim())],
    ["value", valueProblem(value)],
    ["workers", form.workers.length === 0 ? "workersRequired" : null],
    ["expires", endProblem(form.expires, now)],
  ]);
}

export function editProblems(form: AgentAccountForm, account: AgentAccount, now: number): AgentProblems {
  return collect([
    ["workers", form.workers.length === 0 ? "workersRequired" : null],
    ["expires", endProblem(form.expires, now, account.expires_at ? utcDayOf(account.expires_at) : undefined)],
    ["weight", wholeProblem(form.weight, MAX_WEIGHT)],
    ["priority", wholeProblem(form.priority, MAX_PRIORITY)],
  ]);
}

export function renewProblems(value: string, expires: string, now: number): AgentProblems {
  return collect([
    ["value", valueProblem(value)],
    ["expires", endProblem(expires, now)],
  ]);
}

export function putBody(form: AgentAccountForm, value: string): AgentAccountWrite {
  return { env_var: form.envVar.trim(), value: value.trim(), workers: [...form.workers], expires_at: endOf(form.expires) ?? null };
}

export function changeBody(form: AgentAccountForm, account: AgentAccount): AgentAccountChange {
  const body: AgentAccountChange = {};
  const weight = Number(form.weight.trim());
  const priority = Number(form.priority.trim());
  if (weight !== account.weight) body.weight = weight;
  if (priority !== account.priority) body.priority = priority;
  const workers = [...form.workers].sort();
  if (workers.join("\n") !== [...account.workers].sort().join("\n")) body.workers = workers;
  if (form.expires !== (account.expires_at ? utcDayOf(account.expires_at) : "")) body.expires_at = endOf(form.expires) ?? null;
  return body;
}

export function renewBody(value: string, expires: string): AgentAccountChange {
  return expires ? { value: value.trim(), expires_at: endOf(expires) ?? null } : { value: value.trim() };
}
