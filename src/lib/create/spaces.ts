import { asc, eq } from "drizzle-orm";
import type { Db } from "@/db/client";
import { members, spaceMembers, spaces } from "@/db/schema";

/** The brand spaces a member belongs to, with their role in each. */
export async function spacesOf(db: Db, hubLogin: string) {
  return db
    .select({ slug: spaces.slug, name: spaces.name, role: spaceMembers.role })
    .from(spaceMembers)
    .innerJoin(members, eq(members.id, spaceMembers.memberId))
    .innerJoin(spaces, eq(spaces.id, spaceMembers.spaceId))
    .where(eq(members.hubLogin, hubLogin))
    .orderBy(asc(spaces.name));
}

/** One brand space by its slug, with what its admin pages read: hub project, outsourcing costs and brain sync state. */
export async function spaceBySlug(db: Db, slug: string) {
  const [row] = await db
    .select({
      id: spaces.id,
      slug: spaces.slug,
      name: spaces.name,
      hubProject: spaces.hubProject,
      outsourceCosts: spaces.outsourceCosts,
      brainSyncedHash: spaces.brainSyncedHash,
      brainSyncedVersion: spaces.brainSyncedVersion,
      brainSyncedAt: spaces.brainSyncedAt,
      unlicensedPolicy: spaces.unlicensedPolicy,
      defaultRights: spaces.defaultRights,
    })
    .from(spaces)
    .where(eq(spaces.slug, slug));
  return row ?? null;
}

export type Space = NonNullable<Awaited<ReturnType<typeof spaceBySlug>>>;
