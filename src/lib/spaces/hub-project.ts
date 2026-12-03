import { asc, eq } from "drizzle-orm";
import type { Db } from "@/db/client";
import { spaces } from "@/db/schema";
import { audit, type Actor } from "../access/store";
import { hubProfilesOfSpace } from "../crew/campaign";
import { syncCrew, type SyncAction } from "../crew/profiles";
import type { HubCall } from "../dlp";

// A brand space's hub project, set from the Access screen instead of the preset seed: the admin names the project, the
// app asks the hub as that admin (GET /v1/projects/{p}/admin, a route of the seam creative-hub-v1) whether the project
// exists and whether they may manage it, then saves it and writes the change to the audit log. The Sync crew button
// does what `pnpm crew:sync` does for the one space.

const PROJECT = /^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$/;

export class SpaceHubError extends Error {
  constructor(
    readonly status: 400 | 403 | 404 | 502,
    message: string,
  ) {
    super(message);
  }
}

export interface SpaceHubView {
  slug: string;
  name: string;
  hubProject: string | null;
}

export async function listSpaceHubs(db: Db): Promise<SpaceHubView[]> {
  return db.select({ slug: spaces.slug, name: spaces.name, hubProject: spaces.hubProject }).from(spaces).orderBy(asc(spaces.name));
}

/** Set (or, with an empty name, clear) the hub project of a space. `hub` is the hub called as the signed-in admin, so
 * the hub's own answer says whether they may manage the project: 404 no such project, 401 or 403 not theirs.
 * `allowed` is the organization's own projects (the one the platform made for it, and those its spaces are bound to
 * already): the BFF lets calls through to a space's project, so a name outside them would widen the organization's
 * reach on the hub. */
export async function setHubProject(db: Db, hub: HubCall, by: Actor, slug: string, project: string, allowed: ReadonlySet<string>): Promise<SpaceHubView> {
  const [space] = await db.select({ id: spaces.id, slug: spaces.slug, name: spaces.name, hubProject: spaces.hubProject }).from(spaces).where(eq(spaces.slug, slug));
  if (!space) throw new SpaceHubError(404, `no space ${slug}`);
  const next = project.trim();
  if (next) {
    if (!PROJECT.test(next)) throw new SpaceHubError(400, "the project name is not valid");
    if (!allowed.has(next) && next !== space.hubProject) throw new SpaceHubError(403, `the project ${next} is not one of this organization's`);
    let res: Response;
    try {
      res = await hub(`/v1/projects/${encodeURIComponent(next)}/admin`, { method: "GET" });
    } catch {
      throw new SpaceHubError(502, "the hub did not answer");
    }
    if (res.status === 404) throw new SpaceHubError(404, `the hub has no project ${next}`);
    if (res.status === 401 || res.status === 403) throw new SpaceHubError(403, `you are not an admin of the project ${next} on the hub`);
    if (!res.ok) throw new SpaceHubError(502, `the hub refused to show the project ${next} (${res.status})`);
  }
  await db.update(spaces).set({ hubProject: next || null }).where(eq(spaces.id, space.id));
  await audit(db, {
    actor: by,
    category: "access",
    action: next ? "space.hub-project.set" : "space.hub-project.clear",
    target: space.slug,
    result: "ok",
    detail: { from: space.hubProject, to: next || null },
  });
  return { slug: space.slug, name: space.name, hubProject: next || null };
}

/** Write the six crew profiles and the Curator of the space to its hub project: `pnpm crew:sync` for one space. */
export async function syncSpaceCrew(db: Db, hub: HubCall, by: Actor, slug: string): Promise<{ handle: string; action: SyncAction }[]> {
  const [space] = await db.select({ id: spaces.id, slug: spaces.slug, hubProject: spaces.hubProject }).from(spaces).where(eq(spaces.slug, slug));
  if (!space) throw new SpaceHubError(404, `no space ${slug}`);
  if (!space.hubProject) throw new SpaceHubError(400, "the space has no hub project yet");
  try {
    const done = await syncCrew(hub, space.hubProject, await hubProfilesOfSpace(db, space.id));
    await audit(db, { actor: by, category: "access", action: "space.crew.sync", target: space.slug, result: "ok", detail: { project: space.hubProject, changed: done.filter((d) => d.action !== "unchanged").length } });
    return done;
  } catch (e) {
    await audit(db, { actor: by, category: "access", action: "space.crew.sync", target: space.slug, result: "bad", detail: { project: space.hubProject } });
    const status = (e as { status?: number }).status;
    throw new SpaceHubError(status === 401 || status === 403 ? 403 : 502, e instanceof Error ? e.message : "the crew sync failed");
  }
}
