import { NextResponse } from "next/server";
import { and, desc, eq } from "drizzle-orm";
import { db } from "@/db/client";
import { isUniqueViolation } from "@/db/errors";
import { curatorCycles } from "@/db/schema";
import { memberId } from "@/lib/create/store";
import { captureSignals, lastApprovedAt, refreshReplay } from "@/lib/curator/store";
import { guardSpaceRow } from "@/lib/guard";
import { hubAs } from "@/lib/hub-as";

type Ctx = { params: Promise<{ slug: string }> };

/** The space's Curator cycles, the latest first; a hub replay still running is read again from its task run. */
export async function GET(req: Request, ctx: Ctx) {
  const guard = await guardSpaceRow(req, (await ctx.params).slug, "team_lead");
  if (!guard.ok) return guard.response;
  const d = db();
  const cycles = await d
    .select()
    .from(curatorCycles)
    .where(eq(curatorCycles.spaceId, guard.space.id))
    .orderBy(desc(curatorCycles.createdAt))
    .limit(20);
  const project = guard.space.hubProject;
  for (const c of cycles) {
    if (c.status !== "open" || !c.replay || c.replay.mode !== "hub" || c.replay.verdict || !project) continue;
    const replay = await refreshReplay(hubAs(guard.session.token), project, c.replay).catch(() => c.replay);
    if (replay !== c.replay) {
      await d.update(curatorCycles).set({ replay }).where(eq(curatorCycles.id, c.id));
      c.replay = replay;
    }
  }
  return NextResponse.json({ cycles, role: guard.role, hubProject: project });
}

/** Step 1: a new cycle captures the pins and return reasons since the last approved one. One cycle is open at a time. */
export async function POST(req: Request, ctx: Ctx) {
  const guard = await guardSpaceRow(req, (await ctx.params).slug, "team_lead");
  if (!guard.ok) return guard.response;
  const d = db();
  const me = await memberId(d, guard.session.login);
  if (!me) return NextResponse.json({ error: "unknown member" }, { status: 403 });
  const [open] = await d
    .select({ id: curatorCycles.id })
    .from(curatorCycles)
    .where(and(eq(curatorCycles.spaceId, guard.space.id), eq(curatorCycles.status, "open")));
  if (open) return NextResponse.json({ error: "a cycle is already open: finish or reject it", id: open.id }, { status: 409 });
  const signals = await captureSignals(d, guard.space.id, await lastApprovedAt(d, guard.space.id));
  try {
    const [cycle] = await d.insert(curatorCycles).values({ spaceId: guard.space.id, signals, createdBy: me }).returning();
    return NextResponse.json(cycle, { status: 201 });
  } catch (e) {
    // Two requests passed the check above at once: the one-open-cycle index refuses the second.
    if (isUniqueViolation(e)) return NextResponse.json({ error: "a cycle is already open: finish or reject it" }, { status: 409 });
    throw e;
  }
}
