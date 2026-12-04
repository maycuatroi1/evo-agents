import type { HubCall } from "../dlp";
import { HubError } from "../hub";
import { AXES, CREW_ROLES, CURATOR_DEFAULT, ROLE_DEFAULTS, type AxisRule, type CrewPreset, type CrewRole, type Permissions } from "./roles";

// A brand space's crew as agent profiles on the hub: six profiles of the space's hub project, `runs_on: hub`, each
// with its permission ceiling. `syncCrew` creates the missing ones and updates the ones that differ (PATCH with
// `if_version`, so an admin's edit in between is never overwritten blindly): the operations command
// `pnpm crew:sync <preset>` runs it for every brand space of a preset.

/** A hub agent profile of the space: a crew member, or the Curator. */
export interface HubAgent {
  handle: string;
  name: string;
  description: string;
  instructions: string;
  permissions: Permissions;
}

export interface CrewMember extends HubAgent {
  role: CrewRole;
  handle: string;
  name: string;
  description: string;
  instructions: string;
  permissions: Permissions;
}

const closed = { mode: "allowlist" as const, allow: [] as string[] };
const all = { mode: "all" as const, allow: [] as string[] };

/** The six members of a space's crew, from the role defaults and the preset. `skills` names the skills each role may
 * use: the space's skills that are on, live on the hub and assigned to it (src/lib/skills). */
export function crewOf(space: { slug: string; name: string }, preset?: CrewPreset, skills?: Partial<Record<CrewRole, string[]>>): CrewMember[] {
  return CREW_ROLES.map((role) => {
    const base = ROLE_DEFAULTS[role];
    const over = { ...preset?.roles?.[role], ...preset?.brands?.[space.slug]?.roles?.[role] };
    const tools = over.tools ? base.tools.filter((t) => over.tools!.includes(t)) : base.tools;
    const models = over.models ?? preset?.models ?? [];
    const permissions: Permissions = {
      // A crew agent leases no secret but the provider accounts of its routed models (set when the Routing table is
      // applied), takes no skill but the ones assigned to it, runs on no worker and on no other project.
      credential: closed,
      tool: { mode: "allowlist", allow: tools },
      skill: { mode: "allowlist", allow: [...(skills?.[role] ?? [])].sort() },
      worker: closed,
      project: closed,
      model: models.length ? { mode: "allowlist", allow: models } : all,
      runtime: all,
      environment: all,
    };
    return {
      role,
      handle: handleOf(space.slug, base.slug),
      name: over.name ?? base.name,
      description: over.description ?? base.description,
      instructions: [base.instructions, `You work for the brand ${space.name}.`, over.instructions].filter(Boolean).join("\n\n"),
      permissions,
    };
  });
}

/** The hub handle of a space's agent: `<space>-<slug>`. */
export const handleOf = (space: string, slug: string) => `${space}-${slug}`.slice(0, 63);

/** The Curator's hub profile of a space: read only, like the reviewers of the crew. */
export function curatorOf(space: { slug: string; name: string }, preset?: CrewPreset): HubAgent {
  const models = preset?.models ?? [];
  return {
    handle: handleOf(space.slug, CURATOR_DEFAULT.slug),
    name: CURATOR_DEFAULT.name,
    description: CURATOR_DEFAULT.description,
    instructions: [CURATOR_DEFAULT.instructions, `You work for the brand ${space.name}.`].join("\n\n"),
    permissions: {
      credential: closed,
      tool: { mode: "allowlist", allow: CURATOR_DEFAULT.tools },
      skill: closed,
      worker: closed,
      project: closed,
      model: models.length ? { mode: "allowlist", allow: models } : all,
      runtime: all,
      environment: all,
    },
  };
}

/** The ceiling as the crew screen shows it: each axis, `all` or what it allows. */
export function ceilingOf(p: Permissions): Record<string, string[] | "all"> {
  return Object.fromEntries(AXES.map((a) => [a, p[a].mode === "all" ? "all" : p[a].allow]));
}

/** The body of POST .../agents for a member. */
export function profileBody(m: HubAgent) {
  return {
    handle: m.handle,
    name: m.name,
    description: m.description,
    instructions: m.instructions,
    runs_on: "hub" as const,
    permissions: m.permissions,
  };
}

export interface HubProfile {
  handle: string;
  name: string;
  description: string;
  instructions: string;
  runs_on: string;
  permissions: Partial<Record<string, { mode: string; allow?: string[] }>>;
  version: number;
  deleted_at?: string | null;
}

function sameAxis(a: { mode: string; allow?: string[] } | undefined, b: { mode: string; allow: string[] }): boolean {
  const mode = a?.mode ?? "all";
  if (mode !== b.mode) return false;
  if (mode === "all") return true;
  const x = [...(a?.allow ?? [])].sort();
  const y = [...b.allow].sort();
  return x.length === y.length && x.every((v, i) => v === y[i]);
}

/** Who owns a profile's credential axis in a sync. "set": the caller's crew says which provider accounts each agent
 * may lease (the Routing table's Apply, which derives them from the routed models). "keep": the caller does not know
 * (crew:sync and the Sync crew button build the crew with the axis closed), so an existing profile keeps the hub's
 * axis, an allowlist set by Apply or by an admin on the hub; a profile made new starts closed. */
export type CredentialAxis = "set" | "keep";

export interface SyncOptions {
  credential?: CredentialAxis;
}

function axisOf(a: { mode: string; allow?: string[] } | undefined): AxisRule {
  return a?.mode === "allowlist" ? { mode: "allowlist", allow: [...(a.allow ?? [])] } : { mode: "all", allow: [] };
}

/** What differs between the hub's profile and the member, as the PATCH body sends it; null when nothing does. With
 * `credential: "keep"` (the default), the hub's credential axis is kept as it is. */
export function profilePatch(hub: HubProfile, m: HubAgent, opts: SyncOptions = {}): Record<string, unknown> | null {
  const body = profileBody(m);
  const patch: Record<string, unknown> = {};
  for (const k of ["name", "description", "instructions", "runs_on"] as const) if (hub[k] !== body[k]) patch[k] = body[k];
  const want: Permissions =
    (opts.credential ?? "keep") === "keep" && hub.permissions?.credential ? { ...m.permissions, credential: axisOf(hub.permissions.credential) } : m.permissions;
  if (!AXES.every((a) => sameAxis(hub.permissions?.[a], want[a]))) patch.permissions = want;
  return Object.keys(patch).length ? patch : null;
}

export type SyncAction = "created" | "updated" | "unchanged";

const json = { "Content-Type": "application/json" };

/** Create or update a space's crew on its hub project. Needs an admin of the project: the hub answers 403 otherwise.
 * `credential` says whether the crew's credential axes are written or the hub's kept (CredentialAxis). */
export async function syncCrew(hub: HubCall, project: string, crew: HubAgent[], opts: SyncOptions = {}): Promise<{ handle: string; action: SyncAction }[]> {
  const p = encodeURIComponent(project);
  const out: { handle: string; action: SyncAction }[] = [];
  for (const m of crew) {
    const h = encodeURIComponent(m.handle);
    const got = await hub(`/v1/projects/${p}/agents/${h}`, { method: "GET" });
    if (got.status === 404) {
      const res = await hub(`/v1/projects/${p}/agents`, { method: "POST", headers: json, body: JSON.stringify(profileBody(m)) });
      if (!res.ok) throw new HubError(res.status, `the hub refused to create @${m.handle} (${res.status})`);
      out.push({ handle: m.handle, action: "created" });
      continue;
    }
    if (!got.ok) throw new HubError(got.status, `the hub refused to show @${m.handle} (${got.status})`);
    const current = (await got.json()) as HubProfile;
    if (current.deleted_at) throw new HubError(409, `@${m.handle} was deleted on the hub; its handle cannot be taken again`);
    const patch = profilePatch(current, m, opts);
    if (!patch) {
      out.push({ handle: m.handle, action: "unchanged" });
      continue;
    }
    const res = await hub(`/v1/projects/${p}/agents/${h}`, {
      method: "PATCH",
      headers: json,
      body: JSON.stringify({ ...patch, if_version: current.version }),
    });
    if (!res.ok) throw new HubError(res.status, `the hub refused to update @${m.handle} (${res.status})`);
    out.push({ handle: m.handle, action: "updated" });
  }
  return out;
}
