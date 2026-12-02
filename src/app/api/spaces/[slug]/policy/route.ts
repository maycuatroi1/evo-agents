import { NextResponse } from "next/server";
import { eq } from "drizzle-orm";
import { z } from "zod";
import { db } from "@/db/client";
import { spaces } from "@/db/schema";
import { actorOf, audit } from "@/lib/access/store";
import { UNLICENSED_POLICIES, parseRights, type UnlicensedPolicy } from "@/lib/assets/rights";
import { guardSpaceRow } from "@/lib/guard";

type Ctx = { params: Promise<{ slug: string }> };

/** The space's policy for assets with no usage rights (warn by default), and the rights a file copied from a company
 * drive gets. */
export async function GET(req: Request, ctx: Ctx) {
  const guard = await guardSpaceRow(req, (await ctx.params).slug, "viewer");
  if (!guard.ok) return guard.response;
  return NextResponse.json({ unlicensed: guard.space.unlicensedPolicy, defaultRights: guard.space.defaultRights, role: guard.role });
}

const Body = z.object({
  unlicensed: z.enum(UNLICENSED_POLICIES as [UnlicensedPolicy, ...UnlicensedPolicy[]]).optional(),
  /** null clears them; a licence with its channels and regions sets them. */
  defaultRights: z.unknown().optional(),
});

// The space admin's: the Creative Director and the CMO. Audited.
export async function PUT(req: Request, ctx: Ctx) {
  const guard = await guardSpaceRow(req, (await ctx.params).slug, "creative_director");
  if (!guard.ok) return guard.response;
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const set: Partial<typeof spaces.$inferInsert> = {};
  if (parsed.data.unlicensed) set.unlicensedPolicy = parsed.data.unlicensed;
  if (parsed.data.defaultRights !== undefined) {
    if (parsed.data.defaultRights === null) set.defaultRights = null;
    else {
      const r = parseRights(parsed.data.defaultRights);
      if (!r.ok) return NextResponse.json({ error: r.error }, { status: 400 });
      set.defaultRights = r.rights.licence ? r.rights : null;
    }
  }
  if (!Object.keys(set).length) return NextResponse.json({ error: "nothing to change" }, { status: 400 });
  const d = db();
  await d.update(spaces).set(set).where(eq(spaces.id, guard.space.id));
  const actor = await actorOf(d, guard.session.login);
  await audit(d, { actor: { login: actor.login, name: actor.name }, category: "assets", action: "space.rights_policy", target: guard.space.slug, result: "ok", detail: { unlicensed: set.unlicensedPolicy ?? null, defaultRights: set.defaultRights !== undefined } });
  return NextResponse.json({ ok: true });
}
