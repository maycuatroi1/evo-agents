import { NextResponse } from "next/server";
import { atLeast, roleIn, type Role } from "@/db/access";
import { db } from "@/db/client";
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
