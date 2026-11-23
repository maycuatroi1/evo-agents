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
