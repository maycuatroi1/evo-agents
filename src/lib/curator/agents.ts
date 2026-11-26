import { ROLE_DEFAULTS, type CrewRole } from "../crew/roles";
import { handleOf, type HubProfile } from "../crew/profiles";
import type { HubCall } from "../dlp";
import { HubError } from "../hub";
import { instructionsWith } from "./apply";
import type { AgentLine, Applied } from "./loop";

// The part of a Curator update that lives on the hub: lines added to the instructions of the crew's agent profiles
// (GET and PATCH /v1/projects/{p}/agents/{handle}, with if_version so an admin's edit in between is never written
// over). The hub lets only an admin of the project edit a profile, and the app has no identity of its own that is
// one (pnpm crew:sync runs with an operator's token outside the app), so the writes go as the Creative Director: an
// agent the hub refuses with a 403 is left as it is and named in `needAdmin`, and the rest of the update applies.
// Any other refusal puts back the profiles already changed and throws, so the approval rolls back.

const json = { "Content-Type": "application/json" };
const path = (project: string, handle: string) => `/v1/projects/${encodeURIComponent(project)}/agents/${encodeURIComponent(handle)}`;

/** A refusal of the hub after some profiles had changed and could not all be put back: `kept` names them. */
export class AgentsHalfDone extends HubError {
  constructor(
    status: number,
    message: string,
    readonly kept: string[],
  ) {
    super(status, message);
  }
}

/** The agents a refusal left changed on the hub, if it says so. */
export function keptOf(e: unknown): string[] {
  return e instanceof AgentsHalfDone ? e.kept : [];
}

/** "@a, @b" for a reply. */
export const named = (handles: string[]) => handles.map((h) => `@${h}`).join(", ");

const forbidden = (e: unknown) => e instanceof HubError && e.status === 403;

async function readProfile(hub: HubCall, project: string, handle: string): Promise<HubProfile> {
  const res = await hub(path(project, handle), { method: "GET" });
  if (!res.ok) throw new HubError(res.status, `the hub refused to show @${handle} (${res.status})`);
  return (await res.json()) as HubProfile;
}

async function writeInstructions(hub: HubCall, project: string, handle: string, instructions: string, version: number): Promise<void> {
  const res = await hub(path(project, handle), { method: "PATCH", headers: json, body: JSON.stringify({ instructions, if_version: version }) });
  if (!res.ok) throw new HubError(res.status, `the hub refused to update @${handle} (${res.status})`);
}

/** Move an agent's instructions from `from` to `to`, when they are still `from`. False when they moved meanwhile. */
async function swap(hub: HubCall, project: string, handle: string, from: string, to: string): Promise<boolean> {
  const profile = await readProfile(hub, project, handle);
  if (profile.instructions !== from) return false;
  await writeInstructions(hub, project, handle, to, profile.version);
  return true;
}

/** Put back each change of `done` (`back` picks the direction); the throw names the agents that stayed changed. */
async function rollBack(hub: HubCall, project: string, done: Applied["agents"], back: "before" | "after", e: unknown): Promise<never> {
  const kept: string[] = [];
  for (const a of done) {
    const [from, to] = back === "before" ? [a.after, a.before] : [a.before, a.after];
    const ok = await swap(hub, project, a.handle, from, to).catch(() => false);
    if (!ok) kept.push(a.handle);
  }
  const status = e instanceof HubError ? e.status : 502;
  const message = e instanceof Error ? e.message : "the hub refused the agents' update";
  throw new AgentsHalfDone(status, message, kept);
}

/** The lines of a proposal per agent handle of the space. */
export function linesByHandle(space: string, lines: AgentLine[]): Map<string, string[]> {
  const out = new Map<string, string[]>();
  for (const l of lines) {
    const handle = handleOf(space, ROLE_DEFAULTS[l.role as CrewRole].slug);
    out.set(handle, [...(out.get(handle) ?? []), l.line]);
  }
  return out;
}

/** Add the lines to each agent's instructions on the hub. `onChange` sees each profile right after it changed, so
 * the caller can put it back when its own commit fails. An agent the hub refuses with a 403 goes into `needAdmin`;
 * on any other refusal the profiles changed so far are put back and an AgentsHalfDone is thrown. */
export async function applyAgentLines(
  hub: HubCall,
  project: string,
  space: string,
  lines: AgentLine[],
  onChange: (a: Applied["agents"][number]) => void = () => {},
): Promise<{ agents: Applied["agents"]; needAdmin: string[] }> {
  const done: Applied["agents"] = [];
  const needAdmin: string[] = [];
  for (const [handle, add] of linesByHandle(space, lines)) {
    try {
      const profile = await readProfile(hub, project, handle);
      const after = instructionsWith(profile.instructions, add);
      if (after === profile.instructions) continue;
      await writeInstructions(hub, project, handle, after, profile.version);
      const a = { handle, before: profile.instructions, after };
      done.push(a);
      onChange(a);
    } catch (e) {
      if (forbidden(e)) {
        needAdmin.push(handle);
        continue;
      }
      return rollBack(hub, project, done, "before", e);
    }
  }
  return { agents: done, needAdmin };
}

/** Put each agent's instructions back to what they were before the approval, when they are still what it wrote; an
 * agent edited since keeps the edit and is named in `left`, one the hub refuses with a 403 in `needAdmin`. On any
 * other refusal the agents already put back get the approval's text again and an AgentsHalfDone is thrown. */
export async function revertAgentLines(
  hub: HubCall,
  project: string,
  applied: Applied["agents"],
  onChange: (a: Applied["agents"][number]) => void = () => {},
): Promise<{ reverted: string[]; left: string[]; needAdmin: string[] }> {
  const done: Applied["agents"] = [];
  const left: string[] = [];
  const needAdmin: string[] = [];
  for (const a of applied) {
    try {
      if (!(await swap(hub, project, a.handle, a.after, a.before))) {
        left.push(a.handle);
        continue;
      }
      done.push(a);
      onChange(a);
    } catch (e) {
      if (forbidden(e)) {
        needAdmin.push(a.handle);
        continue;
      }
      return rollBack(hub, project, done, "after", e);
    }
  }
  return { reverted: done.map((a) => a.handle), left, needAdmin };
}

/** Put back hub changes after the database refused to record them: `back` "before" undoes an approval's writes,
 * "after" redoes what an undo took away. Returns the agents that could not be put back. */
export async function compensate(hub: HubCall, project: string, done: Applied["agents"], back: "before" | "after"): Promise<string[]> {
  try {
    await rollBack(hub, project, done, back, null);
  } catch (e) {
    return e instanceof AgentsHalfDone ? e.kept : done.map((a) => a.handle);
  }
  return [];
}

/** The handles of the space's agents, by role, as the diff names them. */
export function handlesOf(space: string): Partial<Record<CrewRole, string>> {
  return Object.fromEntries((Object.keys(ROLE_DEFAULTS) as CrewRole[]).map((r) => [r, handleOf(space, ROLE_DEFAULTS[r].slug)]));
}
