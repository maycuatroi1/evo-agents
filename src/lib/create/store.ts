import { and, asc, eq, inArray } from "drizzle-orm";
import type { Db } from "@/db/client";
import { campaigns, creativeSteps, deliverableVersions, members, reviewPins, spaces } from "@/db/schema";
import type { StepKey } from "./flow";

/** A campaign with the slug of its space, for the role check that comes before anything else is read. */
export async function loadCampaign(db: Db, id: string) {
  if (!/^[0-9a-f-]{36}$/.test(id)) return null;
  const rows = await db
    .select({
      id: campaigns.id,
      title: campaigns.title,
      sop: campaigns.sop,
      status: campaigns.status,
      dlpCheck: campaigns.dlpCheck,
      spaceId: campaigns.spaceId,
      space: spaces.slug,
      hubProject: spaces.hubProject,
    })
    .from(campaigns)
    .innerJoin(spaces, eq(spaces.id, campaigns.spaceId))
    .where(eq(campaigns.id, id))
    .limit(1);
  return rows[0] ?? null;
}

export type Campaign = NonNullable<Awaited<ReturnType<typeof loadCampaign>>>;

export async function memberId(db: Db, hubLogin: string): Promise<string | null> {
  const [me] = await db.select({ id: members.id }).from(members).where(eq(members.hubLogin, hubLogin));
  return me?.id ?? null;
}

/** The Angle total saved for a campaign, or null before a complete scorecard was saved. */
export async function angleTotal(db: Db, campaignId: string): Promise<number | null> {
  const [row] = await db
    .select({ score: creativeSteps.score })
    .from(creativeSteps)
    .where(and(eq(creativeSteps.campaignId, campaignId), eq(creativeSteps.step, "angle")));
  return row?.score ?? null;
}

export async function saveStep(
  db: Db,
  campaignId: string,
  step: StepKey,
  payload: Record<string, unknown>,
  score: number | null,
) {
  await db
    .insert(creativeSteps)
    .values({ campaignId, step, payload, score })
    .onConflictDoUpdate({ target: [creativeSteps.campaignId, creativeSteps.step], set: { payload, score } });
}

export async function versionsOf(db: Db, campaignId: string) {
  return db
    .select()
    .from(deliverableVersions)
    .where(eq(deliverableVersions.campaignId, campaignId))
    .orderBy(asc(deliverableVersions.version));
}

/** Everything the desk shows of one campaign: its steps, the versions of its deliverables, their pins and authors. */
export async function campaignView(db: Db, campaign: Campaign) {
  const steps = await db
    .select({ step: creativeSteps.step, payload: creativeSteps.payload, score: creativeSteps.score })
    .from(creativeSteps)
    .where(eq(creativeSteps.campaignId, campaign.id));
  const versions = await versionsOf(db, campaign.id);
  const pins = versions.length
    ? await db
        .select({
          id: reviewPins.id,
          versionId: reviewPins.versionId,
          kind: reviewPins.kind,
          x: reviewPins.x,
          y: reviewPins.y,
          timeMs: reviewPins.timeMs,
          body: reviewPins.body,
          resolved: reviewPins.resolved,
          author: members.displayName,
          createdAt: reviewPins.createdAt,
        })
        .from(reviewPins)
        .innerJoin(members, eq(members.id, reviewPins.createdBy))
        .where(inArray(reviewPins.versionId, versions.map((v) => v.id)))
        .orderBy(asc(reviewPins.createdAt))
    : [];
  const authors = [...new Set(versions.map((v) => v.createdBy))];
  const people = authors.length
    ? Object.fromEntries(
        (await db.select({ id: members.id, name: members.displayName }).from(members).where(inArray(members.id, authors))).map((m) => [m.id, m.name]),
      )
    : {};
  return { campaign, steps, versions, pins, people };
}
