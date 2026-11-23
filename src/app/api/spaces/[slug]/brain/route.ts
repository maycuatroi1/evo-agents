import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { BrainInput, brainHash } from "@/lib/brain/document";
import { BrainChanged, loadBrain, saveBrain } from "@/lib/brain/store";
import { guardSpaceRow } from "@/lib/guard";

type Ctx = { params: Promise<{ slug: string }> };

/** A save names the brain it was made from, the `hash` the GET gave. */
const SaveInput = BrainInput.extend({ base: z.string().regex(/^[0-9a-f]{64}$/, "base: the hash of the brain you edited") });

/** The space's five layers, banned terms and leadership standards, and where its sync with the hub stands. */
export async function GET(req: Request, ctx: Ctx) {
  const guard = await guardSpaceRow(req, (await ctx.params).slug, "viewer");
  if (!guard.ok) return guard.response;
  const { space } = guard;
  const brain = await loadBrain(db(), space);
  return NextResponse.json({
    brain,
    hash: brainHash(brain),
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
  const parsed = SaveInput.safeParse(await req.json().catch(() => null));
  if (!parsed.success) {
    return NextResponse.json({ error: parsed.error.issues[0]?.message ?? "bad request" }, { status: 400 });
  }
  const { base, ...edited } = parsed.data;
  try {
    await saveBrain(db(), guard.space.id, { name: guard.space.name, ...edited }, base);
  } catch (e) {
    if (!(e instanceof BrainChanged)) throw e;
    return NextResponse.json({ error: "the brain changed since you opened it: reload, then edit again" }, { status: 409 });
  }
  return NextResponse.json({ ok: true });
}
