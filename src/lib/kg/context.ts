import { asc, eq } from "drizzle-orm";
import type { Db } from "../../db/client";
import { members, spaceMembers, spaces } from "../../db/schema";
import type { Role } from "../../db/access";
import { indexDeclared, type SpaceInfo } from "./explore";
import { declaredDocs } from "./store";

// What the Graph screen works on for one person: their brand spaces, the enterprise's hub project they share (every
// brand space of an enterprise names the same one), and what the workspace declared of the documents they may see.

export interface GraphSpaceInfo extends SpaceInfo {
  hubProject: string | null;
  role: Role;
}

export interface GraphContext {
  spaces: GraphSpaceInfo[];
  /** The spaces of `project`, the ones the screen shows. */
  shown: GraphSpaceInfo[];
  project: string | null;
  projects: string[];
  index: ReturnType<typeof indexDeclared>;
}

export async function mySpaces(db: Db, login: string): Promise<GraphSpaceInfo[]> {
  return db
    .select({
      id: spaces.id,
      slug: spaces.slug,
      name: spaces.name,
      chatId: spaces.hubChatId,
      hubProject: spaces.hubProject,
      role: spaceMembers.role,
    })
    .from(spaceMembers)
    .innerJoin(members, eq(members.id, spaceMembers.memberId))
    .innerJoin(spaces, eq(spaces.id, spaceMembers.spaceId))
    .where(eq(members.hubLogin, login))
    .orderBy(asc(spaces.name));
}

/** The project most of the person's spaces name; `wanted` when it is one of theirs. */
export function pickProject(list: { hubProject: string | null }[], wanted?: string | null): string | null {
  const counts = new Map<string, number>();
  for (const s of list) if (s.hubProject) counts.set(s.hubProject, (counts.get(s.hubProject) ?? 0) + 1);
  if (wanted && counts.has(wanted)) return wanted;
  return [...counts].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))[0]?.[0] ?? null;
}

export async function graphContext(db: Db, login: string, wanted?: string | null): Promise<GraphContext> {
  const all = await mySpaces(db, login);
  const project = pickProject(all, wanted);
  const shown = all.filter((s) => s.hubProject === project);
  const declared = project ? await declaredDocs(db, shown.map((s) => s.id)) : [];
  return {
    spaces: all,
    shown,
    project,
    projects: [...new Set(all.map((s) => s.hubProject).filter((p): p is string => !!p))].sort(),
    index: indexDeclared(declared, shown),
  };
}
