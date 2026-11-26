import { and, asc, desc, eq, inArray } from "drizzle-orm";
import type { Db } from "@/db/client";
import { campaigns, creativeSteps, deliverableVersions, members, spaceMembers, spaces, videoCuts, videoPins } from "@/db/schema";
import type { Campaign } from "../create/store";
import { ASPECTS, emptyTimeline, readTimeline, type Aspect, type Timeline } from "./timeline";

// The cut of a campaign on Postgres. A change is made under the cut's row lock and counts a revision; a connector
// call never runs under it: the crew reads the cut, works, then applies its change to the cut as it is by then.

export type CutRow = typeof videoCuts.$inferSelect;

export const isAspect = (v: unknown): v is Aspect => typeof v === "string" && (ASPECTS as readonly string[]).includes(v);

export async function cutOf(db: Db, campaignId: string): Promise<CutRow | null> {
  const [row] = await db.select().from(videoCuts).where(eq(videoCuts.campaignId, campaignId));
  return row ?? null;
}

/** The campaign's cut, made empty on first use. */
export async function ensureCut(db: Db, campaign: Campaign, memberId: string): Promise<CutRow> {
  const found = await cutOf(db, campaign.id);
  if (found) return found;
  await db
    .insert(videoCuts)
    .values({ campaignId: campaign.id, spaceId: campaign.spaceId, timeline: emptyTimeline() as unknown as Record<string, unknown>, createdBy: memberId })
    .onConflictDoNothing({ target: videoCuts.campaignId });
  return (await cutOf(db, campaign.id))!;
}

/** Change the cut under its row lock: `fn` gets the timeline and aspect as they are now. */
export async function changeCut(
  db: Db,
  cutId: string,
  fn: (t: Timeline, aspect: Aspect) => { timeline?: Timeline; aspect?: Aspect },
): Promise<CutRow> {
  return db.transaction(async (tx) => {
    const [row] = await tx.select().from(videoCuts).where(eq(videoCuts.id, cutId)).for("update");
    if (!row) throw new Error(`no cut ${cutId}`);
    const out = fn(readTimeline(row.timeline), isAspect(row.aspect) ? row.aspect : "9:16");
    const [next] = await tx
      .update(videoCuts)
      .set({
        ...(out.timeline ? { timeline: out.timeline as unknown as Record<string, unknown> } : {}),
        ...(out.aspect ? { aspect: out.aspect } : {}),
        revision: row.revision + 1,
        updatedAt: new Date(),
      })
      .where(eq(videoCuts.id, cutId))
      .returning();
    return next!;
  });
}

export async function pinsOf(db: Db, cutId: string) {
  return db
    .select({ id: videoPins.id, timeMs: videoPins.timeMs, body: videoPins.body, agent: videoPins.agent, resolved: videoPins.resolved, createdAt: videoPins.createdAt })
    .from(videoPins)
    .where(eq(videoPins.cutId, cutId))
    .orderBy(asc(videoPins.timeMs), asc(videoPins.createdAt));
}

export async function addPin(db: Db, cutId: string, pin: { timeMs: number; body: string; agent?: string | null; memberId: string | null }) {
  const [row] = await db
    .insert(videoPins)
    .values({ cutId, timeMs: pin.timeMs, body: pin.body, agent: pin.agent ?? null, createdBy: pin.memberId })
    .returning({ id: videoPins.id });
  return row!.id;
}

export async function resolvePin(db: Db, cutId: string, pinId: string, resolved: boolean): Promise<boolean> {
  if (!/^[0-9a-f-]{36}$/.test(pinId)) return false;
  const rows = await db
    .update(videoPins)
    .set({ resolved })
    .where(and(eq(videoPins.id, pinId), eq(videoPins.cutId, cutId)))
    .returning({ id: videoPins.id });
  return rows.length > 0;
}

/** The storyboard the cut is built from: the latest storyboard version on the artboard, or else what the Translate
 * step wrote about the video. */
export async function storyboardOf(db: Db, campaignId: string): Promise<string | null> {
  const [v] = await db
    .select({ body: deliverableVersions.body })
    .from(deliverableVersions)
    .where(and(eq(deliverableVersions.campaignId, campaignId), eq(deliverableVersions.format, "storyboard"), eq(deliverableVersions.reverted, false)))
    .orderBy(desc(deliverableVersions.version))
    .limit(1);
  if (v?.body?.trim()) return v.body;
  const [step] = await db
    .select({ payload: creativeSteps.payload })
    .from(creativeSteps)
    .where(and(eq(creativeSteps.campaignId, campaignId), eq(creativeSteps.step, "translate")));
  const p = step?.payload ?? {};
  const text = Object.entries(p)
    .filter(([k, val]) => typeof val === "string" && val.trim() && /storyboard|video|shot/i.test(k))
    .map(([, val]) => val as string)
    .join("\n");
  return text.trim() ? text : null;
}

/** The campaigns of the person's spaces with their cut, if any: what the Video index lists. */
export async function cutsOf(db: Db, hubLogin: string) {
  const mine = db
    .select({ id: spaceMembers.spaceId })
    .from(spaceMembers)
    .innerJoin(members, eq(members.id, spaceMembers.memberId))
    .where(eq(members.hubLogin, hubLogin));
  const rows = await db
    .select({ id: campaigns.id, title: campaigns.title, space: spaces.name, timeline: videoCuts.timeline, aspect: videoCuts.aspect, updatedAt: videoCuts.updatedAt })
    .from(campaigns)
    .innerJoin(spaces, eq(spaces.id, campaigns.spaceId))
    .leftJoin(videoCuts, eq(videoCuts.campaignId, campaigns.id))
    .where(inArray(campaigns.spaceId, mine))
    .orderBy(desc(campaigns.createdAt))
    .limit(200);
  return rows.map((r) => ({ id: r.id, title: r.title, space: r.space, aspect: r.aspect, shots: r.timeline ? readTimeline(r.timeline).shots.length : 0 }));
}
