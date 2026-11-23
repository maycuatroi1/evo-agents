import { NextResponse } from "next/server";
import { eq } from "drizzle-orm";
import { atLeast, roleIn, type Role } from "@/db/access";
import { db } from "@/db/client";
import { members } from "@/db/schema";
import { canManageUpload } from "./dam/asset";
import { loadCampaign, type Campaign } from "./create/store";
import { currentSession, type Session } from "./session";
import { SAFE_METHODS, sameOrigin } from "./same-origin";

export type Guarded = { ok: true; session: Session } | { ok: false; response: NextResponse };

/** Signed in, same-origin on a write, and holding at least `needed` in the brand space; otherwise the refusal. */
export async function guardSpace(req: Request, spaceSlug: string, needed: Role): Promise<Guarded> {
  const session = await currentSession();
  if (!session) return { ok: false, response: NextResponse.json({ error: "not signed in" }, { status: 401 }) };
  if (!SAFE_METHODS.has(req.method) && !sameOrigin(req)) {
    return { ok: false, response: NextResponse.json({ error: "cross-origin write refused" }, { status: 403 }) };
  }
  const role = await roleIn(db(), session.login, spaceSlug);
  if (!role || !atLeast(role, needed)) {
    return { ok: false, response: NextResponse.json({ error: "no access to this space" }, { status: 403 }) };
  }
  return { ok: true, session };
}

/** Guard for parts, abort and complete: the upload's starter, or a team lead and above in its space. */
export async function guardUploadOwner(req: Request, asset: { space: string; createdBy: string }): Promise<Guarded> {
  const guard = await guardSpace(req, asset.space, "member");
  if (!guard.ok) return guard;
  const d = db();
  const role = await roleIn(d, guard.session.login, asset.space);
  const [me] = await d.select({ id: members.id }).from(members).where(eq(members.hubLogin, guard.session.login));
  if (!role || !canManageUpload(role, asset.createdBy, me?.id ?? null)) {
    return { ok: false, response: NextResponse.json({ error: "not your upload" }, { status: 403 }) };
  }
  return guard;
}

export type CampaignGuarded = { ok: true; session: Session; campaign: Campaign } | { ok: false; response: NextResponse };

/** Signed in first, then the campaign, then the role in its space: an id says nothing to who is not signed in. */
export async function guardCampaign(req: Request, id: string, needed: Role): Promise<CampaignGuarded> {
  if (!(await currentSession())) {
    return { ok: false, response: NextResponse.json({ error: "not signed in" }, { status: 401 }) };
  }
  const campaign = await loadCampaign(db(), id);
  if (!campaign) return { ok: false, response: NextResponse.json({ error: "no such campaign" }, { status: 404 }) };
  const guard = await guardSpace(req, campaign.space, needed);
  if (!guard.ok) return guard;
  return { ok: true, session: guard.session, campaign };
}
