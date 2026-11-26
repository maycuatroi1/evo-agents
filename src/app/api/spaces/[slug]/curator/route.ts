import { NextResponse } from "next/server";
import { and, desc, eq, sql } from "drizzle-orm";
import { db } from "@/db/client";
import { isUniqueViolation } from "@/db/errors";
import { curatorCycles } from "@/db/schema";
import { memberId } from "@/lib/create/store";
import { handlesOf } from "@/lib/curator/agents";
import { keptAsIs } from "@/lib/curator/history";
import { CYCLE_DAYS, proposalDiff } from "@/lib/curator/loop";
import { captureSignals, historyThreads, lastApprovedAt, readStats, refreshReplay } from "@/lib/curator/store";
import { guardSpaceRow } from "@/lib/guard";
import { hubAs } from "@/lib/hub-as";
import { templatesOf } from "@/lib/pop/store";

type Ctx = { params: Promise<{ slug: string }> };

/** The space's Curator cycles, the latest first, with the open cycle's proposal as a diff, each agent's share of
 * outputs kept as is and when the next cycle is due; a hub replay still running is read again from its task run. */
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
  const now = new Date();
  const open = cycles.find((c) => c.status === "open" && c.proposal);
  const diff = open?.proposal
    ? proposalDiff(open.proposal, {
        space: guard.space.slug,
        templates: await templatesOf(d, guard.space.id),
        handles: handlesOf(guard.space.slug),
        day: now.toISOString().slice(0, 10),
      })
    : [];
  const [count] = await d.select({ n: sql<number>`count(*)::int` }).from(curatorCycles).where(eq(curatorCycles.spaceId, guard.space.id));
  const latest = cycles[0];
  const nextAt = latest ? new Date(latest.createdAt.getTime() + CYCLE_DAYS * 86_400_000).toISOString() : now.toISOString();
  return NextResponse.json({
    cycles,
    role: guard.role,
    hubProject: project,
    number: count?.n ?? 0,
    nextAt,
    diff,
    kept: keptAsIs(await historyThreads(d, guard.space.id), now.getTime()),
  });
}

/** Step 1: a new cycle captures the pins, the return reasons and the crew's thread history since the last approved
 * one, and how much of the history it read. One cycle is open at a time. */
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
  const since = await lastApprovedAt(d, guard.space.id);
  const signals = await captureSignals(d, guard.space.id, since, await historyThreads(d, guard.space.id));
  const read = await readStats(d, guard.space.id, since);
  try {
    const [cycle] = await d.insert(curatorCycles).values({ spaceId: guard.space.id, signals, read, createdBy: me }).returning();
    return NextResponse.json(cycle, { status: 201 });
  } catch (e) {
    // Two requests passed the check above at once: the one-open-cycle index refuses the second.
    if (isUniqueViolation(e)) return NextResponse.json({ error: "a cycle is already open: finish or reject it" }, { status: 409 });
    throw e;
  }
}
