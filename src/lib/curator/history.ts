import { EventType, type AGUIEvent } from "@ag-ui/core";
import { CREW_ROLES, type CrewRole } from "../crew/roles";
import { inspectText, type HubCall } from "../dlp";
import { QUOTES_PER_PATTERN, quoted, type Pattern, type Quote, type Signal } from "./loop";

// What the Curator reads of a brand space's thread history: the AG-UI events the crew runtime stored for each
// campaign (src/lib/crew/runtime.ts), which carry the hub's run events translated, the app's own checks as tool
// calls and the approval's outcome. From them come the notes of the crew's runs (a person's message to an agent, a
// brain check that flagged an output, a prompt the DLP policy blocked, an output the approval sent back), the share
// of each agent's outputs kept as is, and, with the hub's history search, the quotes a finding shows: each after the
// DLP inspection of the space's hub project.

/** A stored event of a thread, as the Curator reads it. */
export interface HistoryEvent {
  seq: number;
  event: AGUIEvent;
  /** When it was stored, in ms since the epoch: the event's own timestamp wins. */
  at: number;
}

/** A campaign's thread: the crew's state names each task's agent and each hub run's task. */
export interface HistoryThread {
  id: string;
  campaignId: string;
  state: { tasks?: Record<string, { role?: string }> };
  internal: { runs?: Record<string, { task?: string }> };
  events: HistoryEvent[];
}

const obj = (v: unknown): Record<string, unknown> => (typeof v === "object" && v !== null && !Array.isArray(v) ? (v as Record<string, unknown>) : {});
const parse = (s: string): Record<string, unknown> => {
  try {
    return obj(JSON.parse(s));
  } catch {
    return {};
  }
};
const isRole = (v: unknown): v is CrewRole => typeof v === "string" && (CREW_ROLES as readonly string[]).includes(v);
const clip = (s: string, n = 600) => (s.length > n ? `${s.slice(0, n)}...` : s);

/** The app's own tool calls of a thread (brain_check, dlp_inspect, ...): name, arguments and result, in order. */
function toolCalls(events: HistoryEvent[]) {
  const calls = new Map<string, { name: string; args: string; result: string | null; seq: number; at: number }>();
  for (const { event: e, seq, at } of events) {
    if (e.type === EventType.TOOL_CALL_START) calls.set(e.toolCallId, { name: e.toolCallName, args: "", result: null, seq, at });
    else if (e.type === EventType.TOOL_CALL_ARGS) {
      const c = calls.get(e.toolCallId);
      if (c) c.args += e.delta;
    } else if (e.type === EventType.TOOL_CALL_RESULT) {
      const c = calls.get(e.toolCallId);
      if (c) c.result = typeof e.content === "string" ? e.content : JSON.stringify(e.content);
    }
  }
  return [...calls.values()].map((c) => ({ ...c, args: parse(c.args), result: c.result === null ? null : parse(c.result) }));
}

function roleOfTask(t: HistoryThread, key: unknown): CrewRole | null {
  const role = typeof key === "string" ? t.state.tasks?.[key]?.role : undefined;
  return isRole(role) ? role : null;
}

/** The agent of a hub run of the thread, from its subagent id `hub-run-<id>`. */
function roleOfRun(t: HistoryThread, subagentRunId: unknown): CrewRole | null {
  const m = typeof subagentRunId === "string" ? /^hub-run-(\d+)$/.exec(subagentRunId) : null;
  return m ? roleOfTask(t, t.internal.runs?.[m[1]!]?.task) : null;
}

/** An output of a task, as the approval judges it: kept as is (approved), sent back (redone), or not judged yet. */
export interface Judged {
  role: CrewRole;
  task: string;
  at: number;
  kept: boolean;
}

/** Each output the crew made in a thread and what the approval made of it. An output is a task's run that ended
 * done (the brain check of its output marks it); the next start of the same task sends it back; the crew's
 * approval keeps every output not sent back. */
export function judgedOutputs(t: HistoryThread): Judged[] {
  const out: Judged[] = [];
  const pending = new Map<string, { role: CrewRole; at: number }>();
  const outputAt = new Map<number, { task: string; role: CrewRole }>();
  for (const c of toolCalls(t.events)) {
    if (c.name !== "brain_check" || c.args.of !== "output" || typeof c.args.task !== "string") continue;
    const role = roleOfTask(t, c.args.task);
    if (role) outputAt.set(c.seq, { task: c.args.task, role });
  }
  for (const { event: e, seq, at } of t.events) {
    const o = outputAt.get(seq);
    if (o) pending.set(o.task, { role: o.role, at });
    if (e.type === EventType.STEP_STARTED) {
      const p = pending.get(e.stepName);
      if (p) out.push({ role: p.role, task: e.stepName, at: p.at, kept: false });
      pending.delete(e.stepName);
    } else if (e.type === EventType.RUN_FINISHED && obj(e.result).approved === true) {
      for (const [task, p] of pending) out.push({ role: p.role, task, at: p.at, kept: true });
      pending.clear();
    }
  }
  return out;
}

/** Step 1's notes from a thread's history since `since`: a person's message in a crew run, a brain check that
 * flagged an output, a prompt the DLP policy blocked, and an output the approval sent back. */
export function threadSignals(t: HistoryThread, since: number | null): Signal[] {
  const after = (at: number) => since === null || at > since;
  const base = { campaignId: t.campaignId, versionId: null, threadId: t.id };
  const out: Signal[] = [];
  const texts = new Map<string, { role: CrewRole | null; text: string; at: number; seq: number }>();
  for (const { event: e, seq, at } of t.events) {
    if (e.type === EventType.TEXT_MESSAGE_START && e.role === "user") {
      texts.set(e.messageId, { role: roleOfRun(t, (e as { subagentRunId?: string }).subagentRunId), text: "", at, seq });
    } else if (e.type === EventType.TEXT_MESSAGE_CONTENT) {
      const m = texts.get(e.messageId);
      if (m) m.text += e.delta;
    }
  }
  for (const [id, m] of texts) {
    if (!after(m.at) || !m.text.trim()) continue;
    out.push({ ...base, source: "thread", id: `thread:${t.id}:${m.seq}:${id}`.slice(0, 200), text: clip(m.text.trim()), agent: m.role, at: m.at });
  }
  for (const c of toolCalls(t.events)) {
    if (!after(c.at) || !c.result) continue;
    const task = c.args.task;
    const role = roleOfTask(t, task);
    if (c.name === "brain_check" && c.args.of === "output" && c.result.passed === false) {
      const banned = (Array.isArray(c.result.banned) ? c.result.banned : []).filter((x): x is string => typeof x === "string");
      const failed = (Array.isArray(c.result.failed) ? c.result.failed : []).filter((x): x is string => typeof x === "string");
      const parts = [...banned.map((b) => `banned term "${b}"`), ...failed.map((f) => `standard ${f}`)];
      if (parts.length) out.push({ ...base, source: "run", id: `run:${t.id}:${c.seq}`, text: `The brain check flagged ${parts.join(", ")} in the output of ${String(task)}.`, agent: role, at: c.at });
    } else if (c.name === "dlp_inspect" && c.result.blocked === true) {
      out.push({ ...base, source: "run", id: `run:${t.id}:${c.seq}`, text: `The DLP policy blocked the prompt of ${String(task)}.`, agent: role, at: c.at });
    }
  }
  for (const j of judgedOutputs(t)) {
    if (j.kept || !after(j.at)) continue;
    out.push({ ...base, source: "run", id: `return:${t.id}:${j.task}:${j.at}`, text: `The approval sent the output of ${j.task} back.`, agent: j.role, at: j.at });
  }
  return out;
}

export interface KeptRow {
  role: CrewRole;
  kept: number;
  judged: number;
  /** kept / judged, null when none was judged. */
  rate: number | null;
  /** The rate of each period, the oldest first; null for a period with nothing judged. */
  trend: (number | null)[];
}

export const KEPT_DAYS = 14;
export const KEPT_PERIODS = 7;

/** "Kept as is" per agent over the last `days`: the share of its judged outputs the approval kept without sending
 * them back, overall and per period. */
export function keptAsIs(threads: HistoryThread[], now: number, days = KEPT_DAYS, periods = KEPT_PERIODS): KeptRow[] {
  const span = days * 86_400_000;
  const from = now - span;
  const width = span / periods;
  const rows = new Map<CrewRole, { kept: number; judged: number; k: number[]; j: number[] }>();
  for (const role of CREW_ROLES) rows.set(role, { kept: 0, judged: 0, k: Array(periods).fill(0), j: Array(periods).fill(0) });
  for (const t of threads) {
    for (const o of judgedOutputs(t)) {
      if (o.at < from || o.at > now) continue;
      const r = rows.get(o.role)!;
      const i = Math.min(periods - 1, Math.floor((o.at - from) / width));
      r.judged += 1;
      r.j[i]! += 1;
      if (o.kept) {
        r.kept += 1;
        r.k[i]! += 1;
      }
    }
  }
  return CREW_ROLES.map((role) => {
    const r = rows.get(role)!;
    return { role, kept: r.kept, judged: r.judged, rate: r.judged ? r.kept / r.judged : null, trend: r.j.map((j, i) => (j ? r.k[i]! / j : null)) };
  });
}

/** Which agent a review note is about, when the history does not say: the copy carries a quoted phrase or a banned
 * term, a PR text is the Copywriter's, every other format the Visual's. */
export function agentOfNote(note: Signal, format: string | null, body: string | null): CrewRole {
  if (format === "pr") return "copywriter";
  const phrases = quoted(note.text);
  const copy = (body ?? "").toLowerCase();
  if (phrases.length && phrases.some((p) => copy.includes(p))) return "copywriter";
  return format ? "visual" : "copywriter";
}

/** Each pattern with the agents and threads of its notes. */
export function attribute(patterns: Pattern[], signals: Signal[]): Pattern[] {
  const byId = new Map(signals.map((s) => [s.id, s]));
  return patterns.map((p) => {
    const agents: Partial<Record<CrewRole, number>> = {};
    const threads = new Set<string>();
    for (const id of p.signalIds) {
      const s = byId.get(id);
      if (!s) continue;
      if (s.agent) agents[s.agent] = (agents[s.agent] ?? 0) + 1;
      threads.add(s.threadId ?? s.campaignId);
    }
    return { ...p, agents, threads: threads.size };
  });
}

/** One hit of the hub's history search (GET /v1/projects/{p}/curator/history/search). */
export interface HistoryHit {
  source: "transcript" | "run" | "chat";
  at: string | null;
  role: string;
  text: string;
  run_id: number | null;
  chat_id: number | null;
  chat: string | null;
  evidence: string | null;
}

export const HISTORY_SOURCES = ["run", "chat"] as const;

/** The hub's history search of the project: the words in its run logs and group chats, best first. A route the hub
 * refuses (an older hub, or a person who may not read the history) answers null: the cycle goes on without it. */
export async function searchHistory(
  hub: HubCall,
  project: string,
  q: string,
  opts: { since?: string; limit?: number } = {},
): Promise<{ total: number; hits: HistoryHit[] } | null> {
  const params = new URLSearchParams({ q: q.slice(0, 500), limit: String(opts.limit ?? 10) });
  for (const s of HISTORY_SOURCES) params.append("source", s);
  if (opts.since) params.set("since", opts.since);
  // The query goes after the path, so the path stays the one the seam lists.
  const res = await hub(`/v1/projects/${encodeURIComponent(project)}/curator/history/search` + `?${params}`, { method: "GET" });
  if (!res.ok) return null;
  const body = obj(await res.json());
  const hits = (Array.isArray(body.hits) ? body.hits : []).map(obj).map(
    (h): HistoryHit => ({
      source: h.source === "chat" || h.source === "transcript" ? h.source : "run",
      at: typeof h.at === "string" ? h.at : null,
      role: typeof h.role === "string" ? h.role : "",
      text: typeof h.text === "string" ? h.text : "",
      run_id: typeof h.run_id === "number" ? h.run_id : null,
      chat_id: typeof h.chat_id === "number" ? h.chat_id : null,
      chat: typeof h.chat === "string" ? h.chat : null,
      evidence: typeof h.evidence === "string" ? h.evidence : null,
    }),
  );
  return { total: typeof body.total === "number" ? body.total : hits.length, hits };
}

/** The search words of a pattern: a phrase or a term as a phrase, a topic as its word. */
export const queryOf = (p: Pick<Pattern, "kind" | "label">) => (p.kind === "topic" ? p.label : `"${p.label.replace(/"/g, "")}"`);

/** A quote's text through the hub's DLP inspection of the project: what it gives back, or withheld. Without a hub
 * project there is no policy to inspect it with, and the text is not shown. */
export async function inspectQuote(hub: HubCall | null, project: string | null, q: Omit<Quote, "withheld">): Promise<Quote> {
  if (!hub || !project || q.text === null) return { ...q, text: null, withheld: "no_project" };
  try {
    const ins = await inspectText(hub, project, q.text);
    return ins.blocked ? { ...q, text: null, withheld: "blocked" } : { ...q, text: ins.text, withheld: null };
  } catch {
    return { ...q, text: null, withheld: "unavailable" };
  }
}

/** The hub run ids each thread follows, so a hit of the hub's history points back to its thread. */
export function threadOfRun(threads: Pick<HistoryThread, "id" | "campaignId" | "internal">[]): Map<number, { threadId: string; campaignId: string }> {
  const out = new Map<number, { threadId: string; campaignId: string }>();
  for (const t of threads) for (const run of Object.keys(t.internal.runs ?? {})) out.set(Number(run), { threadId: t.id, campaignId: t.campaignId });
  return out;
}

/** The hub's text of a hit without its match marks. */
export const unmark = (s: string) => s.replace(/[«»]/g, "");

/** Step 2's evidence: per pattern the agents and threads of its notes, the count of its words in the hub's history,
 * and up to QUOTES_PER_PATTERN quotes (its own notes first, then the hub's hits that point to a thread of the space),
 * every one through the DLP inspection. */
export async function withEvidence(
  patterns: Pattern[],
  signals: Signal[],
  ctx: { hub: HubCall | null; project: string | null; threads: Pick<HistoryThread, "id" | "campaignId" | "internal">[]; since: string | null },
): Promise<Pattern[]> {
  const byId = new Map(signals.map((s) => [s.id, s]));
  const runs = threadOfRun(ctx.threads);
  return Promise.all(
    attribute(patterns, signals).map(async (p) => {
      const own = p.signalIds
        .map((id) => byId.get(id))
        .filter((s): s is Signal => Boolean(s))
        .sort((a, b) => (b.at ?? 0) - (a.at ?? 0))
        .slice(0, QUOTES_PER_PATTERN)
        .map(
          (s): Omit<Quote, "withheld"> => ({
            signalId: s.id,
            source: s.source,
            campaignId: s.campaignId,
            threadId: s.threadId ?? null,
            agent: s.agent ?? null,
            at: s.at ?? null,
            text: s.text,
          }),
        );
      let historyHits: number | null = null;
      const hub: Omit<Quote, "withheld">[] = [];
      if (ctx.hub && ctx.project) {
        const found = await searchHistory(ctx.hub, ctx.project, queryOf(p), { since: ctx.since ?? undefined }).catch(() => null);
        historyHits = found?.total ?? null;
        for (const h of found?.hits ?? []) {
          const where = h.run_id !== null ? runs.get(h.run_id) : undefined;
          if (!where) continue;
          hub.push({ signalId: `hub:${h.evidence ?? h.run_id}`, source: "hub", campaignId: where.campaignId, threadId: where.threadId, agent: null, at: h.at ? Date.parse(h.at) : null, text: unmark(h.text) });
        }
      }
      const picked = [...own, ...hub].slice(0, QUOTES_PER_PATTERN);
      const quotes = await Promise.all(picked.map((q) => inspectQuote(ctx.hub, ctx.project, q)));
      return { ...p, historyHits, quotes };
    }),
  );
}
