import { and, eq } from "drizzle-orm";
import type { Db } from "./client";
import { members, spaceMembers, spaces } from "./schema";

export const ROLE_RANK = { viewer: 0, member: 1, team_lead: 2, creative_director: 3, cmo: 4 } as const;
export type Role = keyof typeof ROLE_RANK;

export function atLeast(role: Role, needed: Role): boolean {
  return ROLE_RANK[role] >= ROLE_RANK[needed];
}

/** The caller's role in one brand space, or null when they are not in it: every space route goes through this. The
 * workspace role sits on top: a reader of the workspace is a viewer in every space, a deactivated person in none. */
export async function roleIn(db: Db, hubLogin: string, spaceSlug: string): Promise<Role | null> {
  const rows = await db
    .select({ role: spaceMembers.role, workspace: members.workspaceRole, status: members.status })
    .from(spaceMembers)
    .innerJoin(members, eq(members.id, spaceMembers.memberId))
    .innerJoin(spaces, eq(spaces.id, spaceMembers.spaceId))
    .where(and(eq(members.hubLogin, hubLogin), eq(spaces.slug, spaceSlug)))
    .limit(1);
  const row = rows[0];
  if (!row || row.status === "deactivated") return null;
  return row.workspace === "reader" ? "viewer" : row.role;
}
