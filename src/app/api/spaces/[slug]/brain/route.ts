import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { BrainInput, brainHash } from "@/lib/brain/document";
import { loadBrain, saveBrain } from "@/lib/brain/store";
import { guardSpaceRow } from "@/lib/guard";

type Ctx = { params: Promise<{ slug: string }> };

/** The space's five layers, banned terms and leadership standards, and where its sync with the hub stands. */
export async function GET(req: Request, ctx: Ctx) {
  const guard = await guardSpaceRow(req, (await ctx.params).slug, "viewer");
  if (!guard.ok) return guard.response;
  const { space } = guard;
  const brain = await loadBrain(db(), space);
  return NextResponse.json({
    brain,
    role: guard.role,
    sync: {
      hubProject: space.hubProject,
      syncedAt: space.brainSyncedAt,
      hubVersion: space.brainSyncedVersion,
      changedHere: brainHash(brain) !== space.brainSyncedHash,
    },
  });
}

// Editing the brain is the space admin's: the Creative Director and the CMO.
export async function PUT(req: Request, ctx: Ctx) {
  const guard = await guardSpaceRow(req, (await ctx.params).slug, "creative_director");
  if (!guard.ok) return guard.response;
  const parsed = BrainInput.safeParse(await req.json().catch(() => null));
  if (!parsed.success) {
    return NextResponse.json({ error: parsed.error.issues[0]?.message ?? "bad request" }, { status: 400 });
  }
  await saveBrain(db(), guard.space.id, { name: guard.space.name, ...parsed.data });
  return NextResponse.json({ ok: true });
}
