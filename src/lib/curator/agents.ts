import { ROLE_DEFAULTS, type CrewRole } from "../crew/roles";
import { handleOf, type HubProfile } from "../crew/profiles";
import type { HubCall } from "../dlp";
import { HubError } from "../hub";
import { instructionsWith } from "./apply";
import type { AgentLine, Applied } from "./loop";

// The part of a Curator update that lives on the hub: lines added to the instructions of the crew's agent profiles
// (GET and PATCH /v1/projects/{p}/agents/{handle}, with if_version so an admin's edit in between is never written
// over). The approval runs these inside its database transaction: a refusal of the hub throws, the profiles already
// changed are put back, and the transaction rolls back, so the brain, the templates and the agents change together
// or not at all.

const json = { "Content-Type": "application/json" };
const path = (project: string, handle: string) => `/v1/projects/${encodeURIComponent(project)}/agents/${encodeURIComponent(handle)}`;

async function readProfile(hub: HubCall, project: string, handle: string): Promise<HubProfile> {
  const res = await hub(path(project, handle), { method: "GET" });
  if (!res.ok) throw new HubError(res.status, `the hub refused to show @${handle} (${res.status})`);
  return (await res.json()) as HubProfile;
}

async function writeInstructions(hub: HubCall, project: string, handle: string, instructions: string, version: number): Promise<void> {
  const res = await hub(path(project, handle), { method: "PATCH", headers: json, body: JSON.stringify({ instructions, if_version: version }) });
  if (!res.ok) throw new HubError(res.status, `the hub refused to update @${handle} (${res.status})`);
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

/** Add the lines to each agent's instructions on the hub. On a refusal, the profiles changed so far are put back
 * and the refusal is thrown. */
export async function applyAgentLines(hub: HubCall, project: string, space: string, lines: AgentLine[]): Promise<Applied["agents"]> {
  const done: Applied["agents"] = [];
  try {
    for (const [handle, add] of linesByHandle(space, lines)) {
      const profile = await readProfile(hub, project, handle);
      const after = instructionsWith(profile.instructions, add);
      if (after === profile.instructions) continue;
      await writeInstructions(hub, project, handle, after, profile.version);
      done.push({ handle, before: profile.instructions, after });
    }
    return done;
  } catch (e) {
    await revertAgentLines(hub, project, done).catch(() => {});
    throw e;
  }
}

/** Put each agent's instructions back to what they were before the approval, when they are still what it wrote; an
 * agent edited since keeps the edit and is named in `left`. */
export async function revertAgentLines(hub: HubCall, project: string, applied: Applied["agents"]): Promise<{ reverted: string[]; left: string[] }> {
  const reverted: string[] = [];
  const left: string[] = [];
  for (const a of applied) {
    const profile = await readProfile(hub, project, a.handle);
    if (profile.instructions !== a.after) {
      left.push(a.handle);
      continue;
    }
    await writeInstructions(hub, project, a.handle, a.before, profile.version);
    reverted.push(a.handle);
  }
  return { reverted, left };
}

/** The handles of the space's agents, by role, as the diff names them. */
export function handlesOf(space: string): Partial<Record<CrewRole, string>> {
  return Object.fromEntries((Object.keys(ROLE_DEFAULTS) as CrewRole[]).map((r) => [r, handleOf(space, ROLE_DEFAULTS[r].slug)]));
}
