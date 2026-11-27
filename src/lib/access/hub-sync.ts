import type { HubCall } from "../dlp";
import type { Ops } from "../kg/audience";
import { planGrants, type GrantChange, type HubGrant, type MemberStatus, type SyncMember, type WorkspaceRole } from "./model";

// The members' grants on the hub projects of the brand spaces follow their roles in the app, written by the
// workspace's ops identity (EVO_HUB_TOKEN), never by a person's session: an app admin no longer needs a hub admin to
// grant each new person by hand before they can run the crew. The project's admin route is tried first (the ops
// identity as an admin of a self-managed project), then the hub admin's route.

const json = { "Content-Type": "application/json" };
const enc = encodeURIComponent;

interface AdminView {
  levels: string[];
  grants: HubGrant[];
}

export interface ProjectSync {
  project: string;
  changes: GrantChange[];
  failed: { login: string; status: number }[];
  error?: string;
}

async function readView(hub: HubCall, project: string): Promise<AdminView> {
  const res = await hub(`/v1/projects/${enc(project)}/admin`, { method: "GET" });
  if (!res.ok) throw new Error(`the hub refused to show the grants of ${project} (${res.status})`);
  return (await res.json()) as AdminView;
}

/** One change, on the project's admin route, then on the hub admin's when the project is not self-managed. */
async function apply(hub: HubCall, project: string, c: GrantChange): Promise<number> {
  if (c.kind === "keep") return 200;
  const init: RequestInit =
    c.kind === "put"
      ? { method: "PUT", headers: json, body: JSON.stringify({ role: c.role, max_level: c.maxLevel }) }
      : { method: "DELETE" };
  const own = await hub(`/v1/projects/${enc(project)}/admin/grants/${enc(c.login)}`, init);
  if (own.status !== 403) return own.status;
  return (await hub(`/v1/admin/projects/${enc(project)}/grants/${enc(c.login)}`, init)).status;
}

/** Bring each project's grants in step: a member of a space of the project gets the grant of their role; a member the
 * app knows who is in no space of it, or is deactivated, loses the grant the app gave. */
export async function syncProjects(
  ops: Ops,
  all: readonly { login: string; role: WorkspaceRole; status: MemberStatus }[],
  projects: ReadonlyMap<string, ReadonlySet<string>>,
): Promise<ProjectSync[]> {
  const out: ProjectSync[] = [];
  for (const [project, logins] of projects) {
    const members: SyncMember[] = all.map((m) => ({ ...m, status: logins.has(m.login) ? m.status : "deactivated" }));
    try {
      const view = await readView(ops.hub, project);
      const changes = planGrants(members, view.grants, view.levels, ops.login);
      const failed: ProjectSync["failed"] = [];
      for (const c of changes) {
        const status = await apply(ops.hub, project, c);
        if (status >= 400 && !(c.kind === "delete" && status === 404)) failed.push({ login: c.login, status });
      }
      out.push({ project, changes, failed });
    } catch (e) {
      out.push({ project, changes: [], failed: [], error: (e as Error).message });
    }
  }
  return out;
}

/** The audit line of a sync: how many grants were made, changed or taken back, and what failed. */
export function summarize(results: readonly ProjectSync[]): { target: string; result: "ok" | "warn" | "bad"; changed: number; failed: number } {
  const changed = results.reduce((n, r) => n + r.changes.filter((c) => c.kind !== "keep").length, 0);
  const failed = results.reduce((n, r) => n + r.failed.length + (r.error ? 1 : 0), 0);
  const target = `${results.length} hub projects, ${changed} grant changes, ${failed} failed`;
  const none = results.length > 0 && results.every((r) => r.error);
  return { target, changed, failed, result: failed === 0 ? "ok" : none ? "bad" : "warn" };
}
