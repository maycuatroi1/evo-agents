import { asc, eq } from "drizzle-orm";
import type { Db, Tx } from "@/db/client";
import { popPrompts, teams } from "@/db/schema";
import type { PopTemplate } from "./library";

/** Every version of every template of a space: a library of a few hundred is read whole and searched in memory. */
export async function templatesOf(db: Db | Tx, spaceId: string): Promise<PopTemplate[]> {
  return db
    .select({
      id: popPrompts.id,
      slug: popPrompts.slug,
      version: popPrompts.version,
      sop: popPrompts.sop,
      teamSlug: popPrompts.teamSlug,
      purpose: popPrompts.purpose,
      organizationContext: popPrompts.organizationContext,
      promptDetail: popPrompts.promptDetail,
      reuseCount: popPrompts.reuseCount,
      status: popPrompts.status,
      validFrom: popPrompts.validFrom,
      validUntil: popPrompts.validUntil,
    })
    .from(popPrompts)
    .where(eq(popPrompts.spaceId, spaceId));
}

export async function teamsOf(db: Db, spaceId: string) {
  return db.select({ slug: teams.slug, name: teams.name }).from(teams).where(eq(teams.spaceId, spaceId)).orderBy(asc(teams.name));
}
