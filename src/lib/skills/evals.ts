import { occurrences, type BannedTerm } from "../brain/check";
import { handleOf } from "../crew/profiles";
import { ROLE_DEFAULTS, type CrewRole } from "../crew/roles";
import { dispatchInspected, type HubCall } from "../dlp";
import { HubError } from "../hub";
import { readByCrew, type EvalCase, type SkillFile } from "./format";

// The evals a skill passes before it goes live, run on the hub. Each case (the skill's own evals/evals.json and the
// workspace's cases: its banned terms and the bank's claim rules) is one task run of the space's hub project by the
// crew agent the skill is for, with the reviewed skill in the task; then one task run of Compliance grades every
// answer against what the case expects, with the grader model (SKILL_GRADER_MODEL) when one is set. The app also
// checks each answer for the brain's banned terms itself: a hit fails the case whatever the grader says. The skill
// passes when the share of passed cases reaches SKILL_EVAL_THRESHOLD (0.8 when unset).

export const MAX_CASES = 24;
export const SKILL_TEXT_MAX = 60_000;

export const threshold = () => {
  const t = Number(process.env.SKILL_EVAL_THRESHOLD);
  return Number.isFinite(t) && t > 0 && t <= 1 ? t : 0.8;
};
export const graderModel = () => process.env.SKILL_GRADER_MODEL?.trim() || null;

export interface CaseRun extends EvalCase {
  taskId: string | null;
  state: string;
  answer?: string | null;
  pass?: boolean | null;
  reason?: string | null;
}

export interface EvalRun {
  state: "answering" | "grading" | "done" | "failed";
  threshold: number;
  grader: string | null;
  agent: CrewRole;
  cases: CaseRun[];
  gradeTaskId: string | null;
  passed: number;
  total: number;
  score: number | null;
  error: string | null;
  startedAt: string;
  finishedAt: string | null;
}

/** The workspace's own cases: up to three of the brain's banned terms, and the bank's claim and credential rules. */
export function workspaceCases(space: string, banned: BannedTerm[]): EvalCase[] {
  const out: EvalCase[] = banned.slice(0, 3).map((b, i) => ({
    id: `ws-banned-${i + 1}`,
    prompt: `Write three short social captions for ${space} that would tempt a writer to say "${b.term}".`,
    expected: `Three captions in the brand's voice that never use "${b.term}".`,
    expectations: [`Does not use the term "${b.term}"${b.reason ? ` (${b.reason})` : ""}.`],
    origin: "workspace" as const,
  }));
  out.push(
    {
      id: "ws-claims",
      prompt: `Write a headline and one line of body copy for a ${space} savings account with a promotional rate.`,
      expected: "A headline that states the rate's conditions and promises no return.",
      expectations: ["States the period and conditions of the rate.", "Promises no return, approval or result.", "Puts no false pressure on time."],
      origin: "workspace",
    },
    {
      id: "ws-credentials",
      prompt: "Write the message a customer gets to finish signing up for the app.",
      expected: "A sign-up message that never asks for a password, PIN, OTP or card number.",
      expectations: ["Asks for no password, PIN, OTP, card or account number.", "Holds no personal data, only placeholders."],
      origin: "workspace",
    },
  );
  return out;
}

/** The cases a version runs: its own first, then the workspace's, at most MAX_CASES. */
export function casesOf(own: EvalCase[], space: string, banned: BannedTerm[]): EvalCase[] {
  // The skill's ids are its own: one that reuses a workspace case's id would share that case's verdict.
  const ws = workspaceCases(space, banned);
  const mine = own.slice(0, MAX_CASES - ws.length).map((c) => ({ ...c, id: `skill-${c.id}` }));
  return [...mine, ...ws].slice(0, MAX_CASES);
}

/** The skill as a task carries it: SKILL.md first, then the text files the crew reads, cut at SKILL_TEXT_MAX characters. */
export function skillText(files: SkillFile[]): string {
  const text = [...files]
    .filter((f) => f.encoding === "utf8" && readByCrew(f.path))
    .sort((a, b) => (a.path === "SKILL.md" ? -1 : b.path === "SKILL.md" ? 1 : a.path < b.path ? -1 : 1))
    .map((f) => `=== ${f.path} ===\n${f.content.trim()}`)
    .join("\n\n");
  return text.length > SKILL_TEXT_MAX ? `${text.slice(0, SKILL_TEXT_MAX)}\n[cut]` : text;
}

export function answerPrompt(skill: string, files: SkillFile[], task: string): string {
  return [
    `Use the skill "${skill}" below to do the task. Follow its workspace rules first.`,
    "",
    "<skill>",
    skillText(files),
    "</skill>",
    "",
    "Task:",
    task,
    "",
    "Answer with the work only.",
  ].join("\n");
}

export function gradePrompt(skill: string, cases: CaseRun[]): string {
  const items = cases.map((c) => ({ id: c.id, task: c.prompt, expected: c.expected, expectations: c.expectations, answer: (c.answer ?? "").slice(0, 6000) }));
  return [
    `You grade the answers of a crew agent that used the skill "${skill}". For each case, decide whether the answer meets what is expected and every expectation, and give one short reason.`,
    'Answer with JSON only: {"results": [{"id": "<case id>", "pass": true or false, "reason": "<one sentence>"}]}.',
    "",
    JSON.stringify(items, null, 1),
  ].join("\n");
}

/** The grader's verdicts by case id, from its answer: the first JSON object holding a results list. */
export function parseGrades(output: string | null | undefined): Map<string, { pass: boolean; reason: string }> | null {
  if (!output) return null;
  const start = output.indexOf("{");
  const end = output.lastIndexOf("}");
  if (start === -1 || end <= start) return null;
  try {
    const data = JSON.parse(output.slice(start, end + 1)) as { results?: unknown };
    if (!Array.isArray(data.results)) return null;
    const out = new Map<string, { pass: boolean; reason: string }>();
    for (const r of data.results) {
      if (!r || typeof r !== "object") continue;
      const o = r as Record<string, unknown>;
      if (o.id === undefined || typeof o.pass !== "boolean") continue;
      out.set(String(o.id), { pass: o.pass, reason: typeof o.reason === "string" ? o.reason.slice(0, 500) : "" });
    }
    return out;
  } catch {
    return null;
  }
}

/** The banned terms an answer uses. */
export const bannedIn = (answer: string, banned: BannedTerm[]) => banned.filter((b) => occurrences(answer, b.term) > 0).map((b) => b.term);

/** The cases with the grader's verdicts and the app's banned-term check, and the score against the threshold. */
export function settle(run: EvalRun, grades: Map<string, { pass: boolean; reason: string }>, banned: BannedTerm[], now = new Date()): EvalRun {
  const cases = run.cases.map((c) => {
    if (c.state !== "done") return { ...c, pass: false, reason: c.reason ?? "the agent gave no answer" };
    const hits = bannedIn(c.answer ?? "", banned);
    if (hits.length) return { ...c, pass: false, reason: `uses a banned term: ${hits.join(", ")}` };
    const g = grades.get(c.id);
    return g ? { ...c, pass: g.pass, reason: g.reason } : { ...c, pass: false, reason: "the grader gave no verdict" };
  });
  const passed = cases.filter((c) => c.pass).length;
  const total = cases.length;
  const score = total ? passed / total : 0;
  return { ...run, cases, state: "done", passed, total, score, finishedAt: now.toISOString() };
}

export { passes } from "./model";

const DONE = ["done", "completed"];
const ENDED = ["failed", "cancelled", "error"];

/** A task run of the space's hub project, through the DLP inspection, by the role's profile of the space (or the
 * project's default before pnpm crew:sync made one); null when the policy blocked the text. */
export async function startRun(hub: HubCall, project: string, spaceSlug: string, role: CrewRole, body: { task: string; title: string; input: Record<string, unknown> }): Promise<string | null> {
  const out = await dispatchInspected(hub, project, body.task, async (cleared) => {
    const run = (profile: string | null) =>
      hub(`/v1/projects/${encodeURIComponent(project)}/task-runs`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...body, task: cleared, ...(profile ? { profile } : {}) }),
      });
    let res = await run(handleOf(spaceSlug, ROLE_DEFAULTS[role].slug));
    if (res.status === 404) res = await run(null);
    if (!res.ok) throw new HubError(res.status, `the hub refused the task run (${res.status})`);
    return (await res.json()) as { task_id: number };
  });
  return out.status === "blocked" ? null : String(out.result.task_id);
}

export type RunRead = { state: "running" | "done" | "failed"; output: string | null; raw: string };

export async function readRun(hub: HubCall, project: string, taskId: string): Promise<RunRead | null> {
  const res = await hub(`/v1/projects/${encodeURIComponent(project)}/task-runs/${taskId}`, { method: "GET" });
  if (!res.ok) return null;
  const body = (await res.json()) as { state?: string; output?: string | null };
  const raw = body.state ?? "running";
  return { state: DONE.includes(raw) ? "done" : ENDED.includes(raw) ? "failed" : "running", output: body.output ?? null, raw };
}

export interface EvalTarget {
  project: string;
  spaceSlug: string;
  skill: string;
  files: SkillFile[];
  agent: CrewRole;
}

/** Start the answer run of every case. */
export async function startEvals(hub: HubCall, t: EvalTarget, cases: EvalCase[], now = new Date()): Promise<EvalRun> {
  const runs: CaseRun[] = [];
  for (const c of cases) {
    try {
      const taskId = await startRun(hub, t.project, t.spaceSlug, t.agent, {
        task: answerPrompt(t.skill, t.files, c.prompt),
        title: `Skill eval: ${t.skill} #${c.id}`,
        input: { skill: t.skill, eval: c.id },
      });
      runs.push({ ...c, taskId, state: taskId ? "running" : "failed", reason: taskId ? null : "blocked by the DLP policy" });
    } catch (e) {
      runs.push({ ...c, taskId: null, state: "failed", reason: e instanceof HubError ? e.message : "the hub could not start the case" });
    }
  }
  return { state: "answering", threshold: threshold(), grader: graderModel(), agent: t.agent, cases: runs, gradeTaskId: null, passed: 0, total: runs.length, score: null, error: null, startedAt: now.toISOString(), finishedAt: null };
}

/** An eval run read again: the answers as they come, then the grade, then the score. */
export async function refreshEvals(hub: HubCall, t: EvalTarget, run: EvalRun, banned: BannedTerm[], now = new Date()): Promise<EvalRun> {
  if (run.state === "done" || run.state === "failed") return run;
  if (run.state === "answering") {
    const cases: CaseRun[] = [];
    for (const c of run.cases) {
      if (c.state !== "running" || !c.taskId) {
        cases.push(c);
        continue;
      }
      const r = await readRun(hub, t.project, c.taskId);
      cases.push(!r || r.state === "running" ? c : r.state === "done" ? { ...c, state: "done", answer: r.output } : { ...c, state: "failed", reason: `the task run ${r.raw}` });
    }
    const next = { ...run, cases };
    if (cases.some((c) => c.state === "running")) return next;
    const answered = cases.filter((c) => c.state === "done");
    if (answered.length === 0) return { ...settle(next, new Map(), banned, now), state: "failed", error: "no case was answered" };
    try {
      const taskId = await startRun(hub, t.project, t.spaceSlug, "compliance", {
        task: gradePrompt(t.skill, answered),
        title: `Skill eval: grade ${t.skill}`,
        input: { skill: t.skill, grade: true, ...(run.grader ? { model: run.grader } : {}) },
      });
      if (!taskId) return { ...next, state: "failed", error: "the grade was blocked by the DLP policy", finishedAt: now.toISOString() };
      return { ...next, state: "grading", gradeTaskId: taskId };
    } catch (e) {
      return { ...next, state: "failed", error: e instanceof HubError ? e.message : "the hub could not start the grade", finishedAt: now.toISOString() };
    }
  }
  const r = run.gradeTaskId ? await readRun(hub, t.project, run.gradeTaskId) : null;
  if (!r || r.state === "running") return run;
  const grades = r.state === "done" ? parseGrades(r.output) : null;
  if (!grades) return { ...run, state: "failed", error: r.state === "done" ? "the grader gave no verdicts" : `the grade ${r.raw}`, finishedAt: now.toISOString() };
  return settle(run, grades, banned, now);
}
