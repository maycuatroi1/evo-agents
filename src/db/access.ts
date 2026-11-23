import { and, eq } from "drizzle-orm";
import type { Db } from "./client";
import { members, spaceMembers, spaces } from "./schema";

export const ROLE_RANK = { viewer: 0, member: 1, team_lead: 2, creative_director: 3, cmo: 4 } as const;
export type Role = keyof typeof ROLE_RANK;

export function atLeast(role: Role, needed: Role): boolean {
  return ROLE_RANK[role] >= ROLE_RANK[needed];
}

/** The caller's role in one brand space, or null when they are not in it: every space route goes through this. */
export async function roleIn(db: Db, hubLogin: string, spaceSlug: string): Promise<Role | null> {
  const rows = await db
    .select({ role: spaceMembers.role })
    .from(spaceMembers)
    .innerJoin(members, eq(members.id, spaceMembers.memberId))
    .innerJoin(spaces, eq(spaces.id, spaceMembers.spaceId))
    .where(and(eq(members.hubLogin, hubLogin), eq(spaces.slug, spaceSlug)))
    .limit(1);
  return rows[0]?.role ?? null;
}
