import { and, inArray, isNotNull, ne } from "drizzle-orm";
import type { Db } from "@/db/client";
import { members, spaces } from "@/db/schema";
import type { Tenancy } from "../bff";
import type { Org } from "../tenant/context";

/** The organization's bounds as the BFF checks them: its hub projects (its own and its spaces') and its members. */
export async function orgTenancy(db: Db, org: Pick<Org, "hubProject">): Promise<Tenancy> {
  const rows = await db.select({ p: spaces.hubProject }).from(spaces).where(isNotNull(spaces.hubProject));
  const projects = new Set<string>(rows.map((r) => r.p!).filter(Boolean));
  if (org.hubProject) projects.add(org.hubProject);
  return {
    projects,
    async members(logins) {
      if (!logins.length) return new Set();
      const found = await db
        .select({ l: members.hubLogin })
        .from(members)
        .where(and(inArray(members.hubLogin, logins), ne(members.status, "deactivated")));
      return new Set(found.map((r) => r.l));
    },
  };
}
