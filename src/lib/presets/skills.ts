import { and, asc, eq } from "drizzle-orm";
import type { Db } from "@/db/client";
import { members, skillSources, skills, skillVersions } from "@/db/schema";
import { review } from "../skills/compliance";
import { threshold, type EvalRun } from "../skills/evals";
import { readEvals, readManifest } from "../skills/format";
import { afterEvals, defaultAgents } from "../skills/model";
import { workspaceContext, type SpaceRef } from "../skills/store";
import type { PresetSkills } from "./schema";

const SEED_LOGIN = "preset-seed";
const SCORES_FILE = "skills/evals.json";

async function seedMember(db: Db): Promise<string> {
  const [first] = await db.select({ id: members.id }).from(members).where(eq(members.status, "active")).orderBy(asc(members.createdAt)).limit(1);
  if (first) return first.id;
  const [made] = await db
    .insert(members)
    .values({ hubLogin: SEED_LOGIN, displayName: "Preset", workspaceRole: "author", status: "deactivated", source: "invite" })
    .onConflictDoUpdate({ target: members.hubLogin, set: { displayName: "Preset" } })
    .returning({ id: members.id });
  return made!.id;
}

// The preset's recorded score stands in for the hub's evals; the version still waits for a Creative Director.
function recordedRun(score: number, total: number, agent: EvalRun["agent"]): EvalRun {
  const now = new Date().toISOString();
  return { state: "done", threshold: threshold(), grader: SCORES_FILE, agent, cases: [], gradeTaskId: null, passed: Math.round(score * total), total, score, error: null, startedAt: now, finishedAt: now };
}

export async function installPresetSkills(db: Db, space: SpaceRef, bundle: PresetSkills): Promise<{ installed: number; skipped: number }> {
  const memberId = await seedMember(db);
  const ctx = await workspaceContext(db, space);
  const [found] = await db.select().from(skillSources).where(and(eq(skillSources.spaceId, space.id), eq(skillSources.url, bundle.source.url))).limit(1);
  const source =
    found ??
    (await db.insert(skillSources).values({ spaceId: space.id, kind: "upload", label: bundle.source.label, url: bundle.source.url, commit: bundle.source.commit, createdBy: memberId }).returning())[0]!;
  const taken = new Set((await db.select({ name: skills.name }).from(skills).where(eq(skills.spaceId, space.id))).map((r) => r.name.toLowerCase()));
  let installed = 0;
  let skipped = 0;
  for (const item of bundle.items) {
    const { manifest, problems } = readManifest(item.files);
    if (problems.length || taken.has(manifest.name.toLowerCase())) {
      skipped += 1;
      continue;
    }
    const agents = defaultAgents(manifest.category);
    const result = review(item.files, ctx);
    const { files: reviewed, ...compliance } = result;
    const score = bundle.scores[manifest.name];
    const evals = score === undefined || result.blocked ? null : recordedRun(score, Math.max(readEvals(item.files).cases.length, 1), agents[0]!);
    const status = result.blocked ? "blocked" : evals ? afterEvals("install", evals) : "failed";
    const [skill] = await db.insert(skills).values({ spaceId: space.id, sourceId: source.id, dir: item.name, name: manifest.name, description: manifest.description, category: manifest.category, agents }).returning();
    await db.insert(skillVersions).values({
      skillId: skill!.id,
      version: manifest.version,
      origin: "install",
      status,
      commit: bundle.source.commit,
      files: item.files,
      compliance,
      reviewed: result.blocked ? null : reviewed,
      evals,
      authorId: memberId,
    });
    installed += 1;
  }
  return { installed, skipped };
}
