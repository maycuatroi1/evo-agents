import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { guardWorkspaceAdmin, refuseWithout } from "../access/guard";
import { spaceBySlug, type Space } from "../create/spaces";
import { guardSpaceRow } from "../guard";
import type { Session } from "../session";

export type ImportGuarded = { ok: true; session: Session; space: Space } | { ok: false; response: NextResponse };

/** Setting up, changing or removing an import of a company drive: an admin of the workspace whose permission
 * profile allows connectors, as for any other outside connection. */
export async function guardImportAdmin(req: Request, slug: string): Promise<ImportGuarded> {
  const guard = await guardWorkspaceAdmin(req);
  if (!guard.ok) return guard;
  const space = await spaceBySlug(db(), slug);
  if (!space) return { ok: false, response: NextResponse.json({ error: "no such space" }, { status: 404 }) };
  const refused = await refuseWithout(guard.session, "connector", `drive import of ${slug}`);
  if (refused) return { ok: false, response: refused };
  return { ok: true, session: guard.session, space };
}

/** Running an import now: a team lead and above in the space, with connectors allowed by their profile. */
export async function guardImportRun(req: Request, slug: string): Promise<ImportGuarded> {
  const guard = await guardSpaceRow(req, slug, "team_lead");
  if (!guard.ok) return guard;
  const refused = await refuseWithout(guard.session, "connector", `drive import of ${slug}`);
  if (refused) return { ok: false, response: refused };
  return { ok: true, session: guard.session, space: guard.space };
}
