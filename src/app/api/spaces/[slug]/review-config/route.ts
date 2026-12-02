import { NextResponse } from "next/server";
import { eq } from "drizzle-orm";
import { db } from "@/db/client";
import { spaces } from "@/db/schema";
import { actorOf, audit } from "@/lib/access/store";
import { guardSpaceRow } from "@/lib/guard";
import { patchOf, resolveConfig } from "@/lib/review/config";
import { patchFromBody } from "@/lib/review/configure";
import { GATE_CATALOGUE } from "@/lib/review/gates";

type Ctx = { params: Promise<{ slug: string }> };

async function storedOf(id: string): Promise<unknown> {
  const [row] = await db().select({ stored: spaces.reviewConfig }).from(spaces).where(eq(spaces.id, id));
  return row?.stored ?? null;
}

/** The space's sign-off chain and gates, as its campaigns get them unless one sets its own, and the gate catalogue. */
export async function GET(req: Request, ctx: Ctx) {
  const guard = await guardSpaceRow(req, (await ctx.params).slug, "viewer");
  if (!guard.ok) return guard.response;
  const stored = await storedOf(guard.space.id);
  return NextResponse.json({ config: resolveConfig(stored), stored: patchOf(stored), catalogue: GATE_CATALOGUE, role: guard.role });
}

// The space admin's: the Creative Director and the CMO. `chain` or `gates` set replaces, null goes back to the default.
// Audited.
export async function PUT(req: Request, ctx: Ctx) {
  const guard = await guardSpaceRow(req, (await ctx.params).slug, "creative_director");
  if (!guard.ok) return guard.response;
  const d = db();
  const got = await patchFromBody(d, req, await storedOf(guard.space.id));
  if (!got.ok) return got.response;
  await d.update(spaces).set({ reviewConfig: got.patch }).where(eq(spaces.id, guard.space.id));
  const actor = await actorOf(d, guard.session.login);
  await audit(d, { actor: { login: actor.login, name: actor.name }, category: "access", action: "space.review_config", target: guard.space.slug, result: "ok", detail: { levels: got.patch?.chain?.length ?? null, gates: got.patch?.gates ?? null } });
  return NextResponse.json({ config: resolveConfig(got.patch) });
}
