import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { BrainChanged, loadBrain, recordSync, saveBrain } from "@/lib/brain/store";
import { brainHash } from "@/lib/brain/document";
import { syncBrain } from "@/lib/brain/sync";
import { guardSpaceRow } from "@/lib/guard";
import { HubError } from "@/lib/hub";
import { hubAs } from "@/lib/hub-as";

const Body = z.object({ prefer: z.enum(["hub", "workspace"]).optional() });

// Two-way sync of the brain with the hub's knowledge graph. A pull rewrites the space's brain from the hub; a
// conflict changes nothing until the admin names the side that wins. A pull writes only over the brain the sync read:
// one changed meanwhile (a Curator approval, an admin's save) is kept and the sync answers 409.
export async function POST(req: Request, ctx: { params: Promise<{ slug: string }> }) {
  const guard = await guardSpaceRow(req, (await ctx.params).slug, "creative_director");
  if (!guard.ok) return guard.response;
  const parsed = Body.safeParse(await req.json().catch(() => ({})));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const { space, session } = guard;
  if (!space.hubProject) return NextResponse.json({ error: "this space has no hub project to sync with" }, { status: 409 });
  const d = db();
  const local = await loadBrain(d, space);
  try {
    const out = await syncBrain(
      hubAs(session.token),
      space.hubProject,
      space.slug,
      local,
      { syncedHash: space.brainSyncedHash, syncedVersion: space.brainSyncedVersion },
      parsed.data.prefer,
    );
    if (out.action === "conflict") return NextResponse.json(out, { status: 409 });
    if (out.action === "unavailable") return NextResponse.json(out, { status: 503 });
    if (out.action === "pull") await saveBrain(d, space.id, { ...out.brain, name: space.name }, brainHash(local));
    await recordSync(d, space.id, out.hash, out.version);
    return NextResponse.json({ action: out.action, version: out.version });
  } catch (e) {
    if (e instanceof BrainChanged) return NextResponse.json({ error: "the brain changed during the sync: sync again" }, { status: 409 });
    const status = e instanceof HubError ? e.status : undefined;
    return NextResponse.json({ error: e instanceof Error ? e.message : "sync failed", hub_status: status }, { status: 502 });
  }
}
