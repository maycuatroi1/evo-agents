import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { BrainChanged, loadBrain, recordSync } from "@/lib/brain/store";
import { memberIdOf } from "@/lib/connectors/http-api";
import { saveBrainDraft } from "@/lib/knowledge/store";
import { brainHash } from "@/lib/brain/document";
import { syncBrain } from "@/lib/brain/sync";
import { guardSpaceRow } from "@/lib/guard";
import { HubError } from "@/lib/hub";
import { hubAs } from "@/lib/hub-as";

const Body = z.object({ prefer: z.enum(["hub", "workspace"]).optional() });

// Two-way sync of the brain with the hub's knowledge graph. A push sends the approved brain only: the live tables hold
// nothing else, an edit waits in its draft. A pull does not change the live brain: it becomes a draft in review, which
// the Creative Director approves before the agents read it, and the sync is recorded then. A conflict changes nothing
// until the admin names the side that wins; a pull made from a brain that changed meanwhile answers 409.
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
    if (out.action === "pull") {
      const pulled = { ...out.brain, name: space.name };
      if (brainHash(pulled) !== brainHash(local)) {
        await saveBrainDraft(d, space, pulled, brainHash(local), { memberId: await memberIdOf(d, session.login), source: "hub", hubVersion: out.version });
        return NextResponse.json({ action: "pull", version: out.version, review: true });
      }
    }
    await recordSync(d, space.id, out.hash, out.version);
    return NextResponse.json({ action: out.action, version: out.version });
  } catch (e) {
    if (e instanceof BrainChanged) return NextResponse.json({ error: "the brain changed during the sync: sync again" }, { status: 409 });
    const status = e instanceof HubError ? e.status : undefined;
    return NextResponse.json({ error: e instanceof Error ? e.message : "sync failed", hub_status: status }, { status: 502 });
  }
}
