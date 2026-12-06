import { contentText } from "./log-model";
import type { RunEvent } from "./queries";
import { commandGist, unwrapShell } from "./shell-command";

export type TaskKind = "agent" | "command" | "other";
export type TaskStatus = "running" | "completed" | "failed" | "stopped";

export type RunTask = {
  id: string;
  kind: TaskKind;
  type: string;
  name: string;
  agentType: string | null;
  parent: string | null;
  background: boolean;
  callId: string | null;
  status: TaskStatus;
  startedAt: string;
  endedAt: string | null;
  activity: string | null;
  lastTool: string | null;
  toolUses: number | null;
  tokens: number | null;
  summary: string | null;
  prompt: string | null;
  result: string | null;
  command: string | null;
  firstSeq: number;
  seq: number;
};

export const PARENT_TOOL_CALL = "parentToolCallId";

export function parentOf(event: Pick<RunEvent, "body">): string | null {
  const body = event.body as Raw | null;
  const meta = body && typeof body === "object" ? (body as Raw)._meta : null;
  if (!meta || typeof meta !== "object" || Array.isArray(meta)) return null;
  return text((meta as Raw)[PARENT_TOOL_CALL]);
}

export function eventsOfAgent<T extends Pick<RunEvent, "body">>(events: readonly T[], call: string | null): T[] {
  return events.filter((event) => parentOf(event) === call);
}

export function namesAgents(events: readonly Pick<RunEvent, "body">[]): boolean {
  return events.some((event) => parentOf(event) !== null);
}

export const AGENT_TOOLS: ReadonlySet<string> = new Set(["Agent", "Task"]);

const ASSIGNMENTS = /^(?:[A-Za-z_][A-Za-z0-9_]*=(?:"[^"]*"|'[^']*'|[^\s;&|]*)\s+)+/;

export function commandName(command: string): string {
  const whole = unwrapShell(command.trim());
  const gist = commandGist(whole);
  const rest = gist.replace(ASSIGNMENTS, "").trim();
  // commandGist keeps the last part of a command that is setup only: such a command has no program to name it by.
  if (/^(?:cd|export)\s/.test(rest) && !/&&|;|\|/.test(rest)) return whole;
  return rest || gist;
}

const LAUNCHED = /^Async agent launched/;
const AGENT_TRAILER = /\n+agentId: [\s\S]*$/;

function callReport(output: string | null): string | null {
  if (!output || LAUNCHED.test(output.trim())) return null;
  return text(output.replace(AGENT_TRAILER, ""));
}

const ASK_LINES = 16;
const ASK_HEAD = /^\s*(?:#{1,6}\s+|\*\*)?\s*(?:report|return|reply|respond|deliverables?|output format|what to (?:report|return)|when (?:you are )?done|final (?:report|answer|message))\b/i;
const HEADING = /^\s*#{1,6}\s+/;

export function reportAsk(prompt: string | null): string | null {
  if (!prompt) return null;
  const lines = prompt.split("\n");
  const start = lines.findIndex((line) => ASK_HEAD.test(line));
  if (start < 0) return null;
  const level = HEADING.test(lines[start]) ? (/^\s*(#+)/.exec(lines[start])?.[1].length ?? 1) : 7;
  const taken: string[] = [lines[start]];
  for (const line of lines.slice(start + 1)) {
    const heading = /^\s*(#+)\s+/.exec(line);
    if (heading && heading[1].length <= level) break;
    if (taken.length >= ASK_LINES) break;
    taken.push(line);
  }
  return text(taken.join("\n"));
}

export function briefLines(prompt: string | null, lines = 3, chars = 240): string[] {
  if (!prompt) return [];
  return prompt
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean)
    .slice(0, lines)
    .map((line) => (line.length > chars ? `${line.slice(0, chars - 1)}…` : line));
}

export function taskOf(tasks: readonly RunTask[], id: string | null): RunTask | null {
  if (!id) return null;
  return tasks.find((task) => task.id === id) ?? tasks.find((task) => task.callId === id) ?? null;
}

type Raw = Record<string, unknown>;

const SUBTYPES = new Set(["task_started", "task_progress", "task_updated", "task_notification"]);
const ENDS: Record<string, TaskStatus> = { completed: "completed", failed: "failed", stopped: "stopped", killed: "stopped" };
const ACTIVITY_PREFIX = "Running ";

const text = (value: unknown): string | null => (typeof value === "string" && value.trim() ? value.trim() : null);
const count = (value: unknown): number | null => (typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : null);

function kindOf(type: string): TaskKind {
  if (type === "local_agent") return "agent";
  if (type === "local_bash") return "command";
  return "other";
}

function taskEvent(event: RunEvent): Raw | null {
  if (event.kind !== "output") return null;
  const raw = (event.body as Raw | null)?.raw;
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const data = raw as Raw;
  if (data.type !== "system" || !SUBTYPES.has(data.subtype as string) || !text(data.task_id)) return null;
  return data;
}

function firstLine(value: unknown): string | null {
  const found = text(value);
  return found ? found.split("\n", 1)[0].trim() || null : null;
}

const FENCE = /^(?:`{3,}|~{3,})/;
const FIELD = /^[a-z][a-z0-9_]*:(?:\s|$)/;

export function headline(value: unknown): string | null {
  const found = text(value);
  if (!found) return null;
  const lines = found.split("\n").map((line) => line.trim()).filter((line) => line && !FENCE.test(line));
  if (lines.length === 0) return null;
  if (lines.length > 1 && FIELD.test(lines[0]) && FIELD.test(lines[1])) return null;
  const line = lines[0].replace(/^#{1,6}\s+/, "").replace(/^\*\*(.+?)\*\*:?$/, "$1").trim();
  return line || null;
}

export function runTasks(events: readonly RunEvent[]): RunTask[] {
  const tasks = new Map<string, Reading>();
  const calls = new Map<string, StartCall>();
  const seen = new Set<number>();
  const ordered = [...events].sort((a, b) => a.seq - b.seq);
  for (const event of ordered) {
    if (seen.has(event.seq)) continue;
    seen.add(event.seq);
    readCall(event, calls);
    const data = taskEvent(event);
    if (!data) continue;
    const id = data.task_id as string;
    let task = tasks.get(id);
    if (!task) {
      const type = text(data.task_type) ?? (text(data.subagent_type) ? "local_agent" : "unknown");
      task = {
        id,
        kind: kindOf(type),
        type,
        name: text(data.description) ?? id,
        agentType: null,
        parent: null,
        background: false,
        callId: null,
        status: "running",
        startedAt: event.at,
        endedAt: null,
        activity: null,
        lastTool: null,
        toolUses: null,
        tokens: null,
        summary: null,
        prompt: null,
        result: null,
        command: null,
        firstSeq: event.seq,
        seq: event.seq,
      };
      tasks.set(id, task);
    }
    task.seq = event.seq;
    task.agentType = text(data.subagent_type) ?? task.agentType;
    task.parent = text(data.parent_task_id) ?? task.parent;
    task.callId = text(data.tool_use_id) ?? task.callId;
    const usage = data.usage as Raw | undefined;
    if (usage && typeof usage === "object") {
      task.toolUses = count(usage.tool_uses) ?? task.toolUses;
      task.tokens = count(usage.total_tokens) ?? task.tokens;
    }
    switch (data.subtype) {
      case "task_started":
        // A task that starts again (a subagent woken by its own background command) runs again.
        if (text(data.task_type)) {
          task.type = data.task_type as string;
          task.kind = kindOf(task.type);
        }
        task.name = text(data.description) ?? task.name;
        task.prompt = text(data.prompt) ?? task.prompt;
        task.background = data.is_backgrounded === true;
        task.status = "running";
        task.endedAt = null;
        break;
      case "task_progress": {
        const said = text(data.description);
        task.activity = said ? (said.startsWith(ACTIVITY_PREFIX) ? said.slice(ACTIVITY_PREFIX.length) : said) : task.activity;
        task.lastTool = text(data.last_tool_name) ?? task.lastTool;
        break;
      }
      case "task_updated": {
        const patch = data.patch as Raw | undefined;
        if (patch && typeof patch === "object") {
          if (typeof patch.is_backgrounded === "boolean") task.background = patch.is_backgrounded;
          const ended = ENDS[patch.status as string];
          if (ended && task.status === "running") {
            task.status = ended;
            task.endedAt = event.at;
          }
        }
        break;
      }
      case "task_notification": {
        // How it ended, which task_updated may have said first (killed there is stopped here).
        task.status = ENDS[data.status as string] ?? "completed";
        task.endedAt ??= event.at;
        // A new report replaces an earlier turn's even when it has no line of prose (headline null).
        if (text(data.summary)) task.summary = task.kind === "agent" ? headline(data.summary) : firstLine(data.summary);
        if (task.kind === "agent") task.notified = text(data.summary) ?? task.notified;
        break;
      }
    }
  }
  return finish([...tasks.values()], calls);
}

type StartCall = {
  seq: number;
  at: string;
  title: string | null;
  input: Raw | null;
  status: string | null;
  output: string | null;
  endedAt: string | null;
};

function readCall(event: RunEvent, calls: Map<string, StartCall>) {
  if (event.kind !== "tool_call" && event.kind !== "tool_call_update") return;
  const body = event.body as Raw | null;
  if (!body || typeof body !== "object") return;
  const id = text(body.toolCallId) ?? text(body.id);
  if (!id) return;
  let found = calls.get(id);
  if (!found) {
    found = { seq: event.seq, at: event.at, title: null, input: null, status: null, output: null, endedAt: null };
    calls.set(id, found);
  }
  found.title = text(body.title) ?? found.title;
  const input = body.rawInput ?? body.input;
  if (input && typeof input === "object" && !Array.isArray(input)) found.input = input as Raw;
  const status = text(body.status);
  if (status) found.status = status;
  if (event.kind === "tool_call_update") {
    found.output = contentText(body.content) ?? (typeof body.rawOutput === "string" ? body.rawOutput : null) ?? found.output;
    if (status === "completed" || status === "failed") found.endedAt = event.at;
  }
}

type Reading = RunTask & { notified?: string | null };

function finish(read: Reading[], calls: Map<string, StartCall>): RunTask[] {
  const named = new Set(read.map((task) => task.callId).filter((id): id is string => id !== null));
  const tasks: RunTask[] = read.map(({ notified = null, ...task }) => {
    const started = task.callId ? calls.get(task.callId) : undefined;
    if (task.kind === "agent") {
      task.prompt ??= text(started?.input?.prompt);
      const report = callReport(started?.output ?? null);
      task.result = task.background ? (notified ?? report) : (report ?? notified);
    } else if (task.kind === "command") {
      const line = text(started?.input?.command) ?? text(started?.input?.cmd);
      task.command = line ? commandName(line) : null;
    }
    return task;
  });
  // An Agent call no task event names, from a runtime that sends none: a subagent of its own.
  for (const [id, call] of calls) {
    if (named.has(id) || !call.title || !AGENT_TOOLS.has(call.title)) continue;
    const input = call.input ?? {};
    const launched = !!call.output && LAUNCHED.test(call.output.trim());
    const ended = !launched && (call.status === "completed" || call.status === "failed");
    tasks.push({
      id,
      kind: "agent",
      type: "local_agent",
      name: text(input.description) ?? text(input.name) ?? id,
      agentType: text(input.subagent_type),
      parent: null,
      background: launched || input.run_in_background === true,
      callId: id,
      status: ended ? (call.status === "failed" ? "failed" : "completed") : "running",
      startedAt: call.at,
      endedAt: ended ? call.endedAt : null,
      activity: null,
      lastTool: null,
      toolUses: null,
      tokens: null,
      summary: headline(callReport(call.output)),
      prompt: text(input.prompt),
      result: callReport(call.output),
      command: null,
      firstSeq: call.seq,
      seq: call.seq,
    });
  }
  return tasks.sort((a, b) => a.firstSeq - b.firstSeq);
}
