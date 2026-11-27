import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { SAFE_METHODS, sameOrigin } from "../same-origin";
import { currentSession, type Session } from "../session";
import type { AuditCategory, Permission } from "./model";
import { actorOf, audit, can, isWorkspaceAdmin, type Actor } from "./store";

// The server half of the Access screen: what a route checks, whatever the page shows or hides.

export type AccessGuarded = { ok: true; session: Session; actor: Actor } | { ok: false; response: NextResponse };

/** Signed in, an admin of the app (or of the hub), and same-origin on a write. */
export async function guardWorkspaceAdmin(req: Request): Promise<AccessGuarded> {
  const session = await currentSession();
  if (!session) return { ok: false, response: NextResponse.json({ error: "not signed in" }, { status: 401 }) };
  if (!SAFE_METHODS.has(req.method) && !sameOrigin(req)) {
    return { ok: false, response: NextResponse.json({ error: "cross-origin write refused" }, { status: 403 }) };
  }
  const d = db();
  if (!(await isWorkspaceAdmin(d, session))) return { ok: false, response: NextResponse.json({ error: "admins only" }, { status: 403 }) };
  return { ok: true, session, actor: await actorOf(d, session.login, session.name) };
}

/** Signed in and same-origin on a write: a route then asks `refuseWithout` for the permission it needs. */
export async function guardSignedIn(req: Request): Promise<AccessGuarded> {
  const session = await currentSession();
  if (!session) return { ok: false, response: NextResponse.json({ error: "not signed in" }, { status: 401 }) };
  if (!SAFE_METHODS.has(req.method) && !sameOrigin(req)) {
    return { ok: false, response: NextResponse.json({ error: "cross-origin write refused" }, { status: 403 }) };
  }
  return { ok: true, session, actor: await actorOf(db(), session.login, session.name) };
}

const CATEGORY: Record<Permission, AuditCategory> = { connector: "connector", video: "assets", skill: "access", rule: "access", budget: "budget" };
const DOING: Record<Permission, string> = {
  connector: "permission.connector",
  video: "permission.video",
  skill: "permission.skill",
  rule: "permission.rule",
  budget: "permission.budget",
};

/** The 403 of a route whose person's profile turns `permission` off, written to the audit log; null when allowed.
 * Call it after the route's own guard, so a refusal says nothing to who may not see the target. */
export async function refuseWithout(session: Session, permission: Permission, target: string): Promise<NextResponse | null> {
  const d = db();
  const verdict = await can(d, session, permission);
  if (verdict.allowed) return null;
  await audit(d, {
    actor: { login: session.login, name: verdict.actor.name },
    category: CATEGORY[permission],
    action: DOING[permission],
    target,
    result: "bad",
    detail: { role: verdict.actor.role, source: verdict.source },
  });
  return NextResponse.json({ error: `your permission profile does not allow this (${permission})`, permission }, { status: 403 });
}
