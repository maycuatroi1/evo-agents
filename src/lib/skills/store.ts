import { and, asc, desc, eq, inArray, ne } from "drizzle-orm";
import type { Db } from "@/db/client";
import { skillSources, skills, skillVersions, spaces } from "@/db/schema";
import { loadBrain } from "../brain/store";
import { docSlug } from "../brain/document";
import { CREW_ROLES, type CrewRole } from "../crew/roles";
import type { HubCall } from "../dlp";
import { HubError } from "../hub";
import { activeRules } from "../rules/store";
import { under, unwrap, type RawFile } from "./archive";
import { review, type WorkspaceContext } from "./compliance";
import { diffFiles } from "./diff";
import { answerPrompt, casesOf, readRun, refreshEvals, startEvals, startRun, type EvalTarget } from "./evals";
import { findSkillDirs, readEvals, readManifest, toSkillFiles, type SkillFile } from "./format";
import { newerTag, type GitFetcher } from "./git";
import { publishSkill, type PutBlob } from "./hub";
import { afterEvals, defaultAgents, skillsByRole } from "./model";

// The server side of the crew's skills: install a source's skills, review each with Compliance and run its evals on
// the hub, read the runs again as the screen asks, publish a version to the hub when it goes live, and give the crew
// sync the skill names each agent may use.

export type SkillRow = typeof skills.$inferSelect;
export type VersionRow = typeof skillVersions.$inferSelect;
export type SourceRow = typeof skillSources.$inferSelect;

export interface SpaceRef {
  id: string;
  slug: string;
  name: string;
  hubProject: string | null;
}

export interface Actor {
  memberId: string;
  hub: HubCall | null;
  put?: PutBlob;
}

export const MAX_SKILLS_PER_SOURCE = 60;

/** The files of the skill in `dir`, without those of a skill nested under it: what is under a nested SKILL.md belongs
 * to that one. */
function ownFiles(files: RawFile[], dirs: string[], dir: string) {
  const nested = dirs.filter((d) => d !== dir && (dir === "" || d.startsWith(`${dir}/`)));
  return toSkillFiles(under(files, dir).filter((f) => !nested.some((n) => `${dir ? `${dir}/` : ""}${f.path}`.startsWith(`${n}/`))));
}

/** What Compliance adds of the workspace: the brain's banned terms and layers, and the active brand locks. */
export async function workspaceContext(db: Db, space: SpaceRef): Promise<WorkspaceContext> {
  const brain = await loadBrain(db, space);
  const locks = (await activeRules(db, space.id)).map((r) => ({ title: r.title, subtype: r.subtype, text: r.text, onViolation: r.onViolation }));
  return { space: space.name, brainDoc: docSlug(space.slug), banned: brain.banned, layers: brain.layers, locks };
}

/** The skill names each role of the space's crew may use: what the crew sync writes into the skill axis. */
export async function crewSkills(db: Db, spaceId: string): Promise<Record<CrewRole, string[]>> {
  const rows = await db.select({ name: skills.name, status: skills.status, liveVersionId: skills.liveVersionId, agents: skills.agents }).from(skills).where(eq(skills.spaceId, spaceId));
  return skillsByRole(rows);
}

/** Review a version with Compliance and start its evals: blocked, evaluating, or failed when they cannot run. */
export async function reviewAndEvaluate(db: Db, space: SpaceRef, skill: SkillRow, version: VersionRow, actor: Actor, ctx?: WorkspaceContext): Promise<VersionRow> {
  const result = review(version.files, ctx ?? (await workspaceContext(db, space)));
  const { files: reviewed, ...compliance } = result;
  if (result.blocked) {
    const [out] = await db.update(skillVersions).set({ status: "blocked", compliance, reviewed: null, evals: null, updatedAt: new Date() }).where(eq(skillVersions.id, version.id)).returning();
    return out ?? version;
  }
  const own = readEvals(reviewed);
  const banned = ctx?.banned ?? (await loadBrain(db, space)).banned;
  const cases = casesOf(own.cases, space.name, banned);
  if (!space.hubProject || !actor.hub) {
    const evals = { state: "failed" as const, threshold: 0, grader: null, agent: skill.agents[0] ?? "copywriter", cases: [], gradeTaskId: null, passed: 0, total: cases.length, score: null, error: "the space has no hub project: the evals run on the hub, so the skill cannot go live", startedAt: new Date().toISOString(), finishedAt: new Date().toISOString() };
    const [out] = await db.update(skillVersions).set({ status: "failed", compliance, reviewed, evals, updatedAt: new Date() }).where(eq(skillVersions.id, version.id)).returning();
    return out ?? version;
  }
  const target: EvalTarget = { project: space.hubProject, spaceSlug: space.slug, skill: skill.name, files: reviewed, agent: skill.agents[0] ?? defaultAgents(skill.category)[0]! };
  const evals = await startEvals(actor.hub, target, cases);
  const [out] = await db.update(skillVersions).set({ status: "evaluating", compliance, reviewed, evals, updatedAt: new Date() }).where(eq(skillVersions.id, version.id)).returning();
  return out ?? version;
}

/** A version whose evals run on the hub, read again: ready, waiting for approval or failed once they are done. */
export async function refreshVersion(db: Db, space: SpaceRef, skill: SkillRow, version: VersionRow, actor: Actor): Promise<VersionRow> {
  if (version.status !== "evaluating" || !version.evals || !version.reviewed || !space.hubProject || !actor.hub) return version;
  const target: EvalTarget = { project: space.hubProject, spaceSlug: space.slug, skill: skill.name, files: version.reviewed, agent: version.evals.agent };
  const banned = (await loadBrain(db, space)).banned;
  const evals = await refreshEvals(actor.hub, target, version.evals, banned);
  if (JSON.stringify(evals) === JSON.stringify(version.evals)) return version;
  const done = evals.state === "done" || evals.state === "failed";
  const [out] = await db
    .update(skillVersions)
    .set({ evals, ...(done ? { status: afterEvals(version.origin, evals) } : {}), updatedAt: new Date() })
    .where(and(eq(skillVersions.id, version.id), eq(skillVersions.status, "evaluating")))
    .returning();
  return out ?? version;
}

/** Publish a reviewed version to the hub and make it the skill's live one, the one before it superseded. */
export async function goLive(db: Db, space: SpaceRef, skill: SkillRow, version: VersionRow, actor: Actor, source: SourceRow | null, approvedBy?: string): Promise<{ skill: SkillRow; version: VersionRow }> {
  if (!space.hubProject || !actor.hub) throw new HubError(409, "the space has no hub project to publish the skill to");
  if (!version.reviewed) throw new HubError(409, "the version has no reviewed files");
  const pub = await publishSkill(actor.hub, space.hubProject, skill.name, version.reviewed, { repo: source?.kind === "git" ? source.url : null, commit: version.commit }, actor.put);
  return db.transaction(async (tx) => {
    const now = new Date();
    if (skill.liveVersionId && skill.liveVersionId !== version.id) {
      await tx.update(skillVersions).set({ status: "superseded", updatedAt: now }).where(eq(skillVersions.id, skill.liveVersionId));
    }
    const [v] = await tx
      .update(skillVersions)
      .set({ status: "live", hub: { version: pub.version, sha256: pub.sha256 }, ...(approvedBy ? { approvedBy, approvedAt: now } : {}), updatedAt: now })
      .where(and(eq(skillVersions.id, version.id), eq(skillVersions.status, version.status)))
      .returning();
    if (!v) throw new HubError(409, "the skill moved: reload");
    const meta = readManifest(version.reviewed!).manifest;
    const [s] = await tx
      .update(skills)
      .set({ status: "enabled", liveVersionId: version.id, description: meta.description || skill.description, category: meta.category, updatedAt: now })
      .where(eq(skills.id, skill.id))
      .returning();
    if (source?.kind === "git" && version.origin === "update") {
      await tx.update(skillSources).set({ ref: version.ref, commit: version.commit }).where(eq(skillSources.id, source.id));
    }
    return { skill: s!, version: v! };
  });
}

export interface Installed {
  installed: { id: string; name: string; status: string }[];
  skipped: { dir: string; why: string }[];
}

/** Install the skills a package or a commit holds, each with its first version reviewed and its evals started. */
export async function installFrom(db: Db, space: SpaceRef, source: SourceRow, raw: RawFile[], actor: Actor): Promise<Installed> {
  const files = unwrap(raw);
  const dirs = findSkillDirs(files).slice(0, MAX_SKILLS_PER_SOURCE);
  const out: Installed = { installed: [], skipped: [] };
  if (dirs.length === 0) out.skipped.push({ dir: "", why: "no SKILL.md in the package" });
  const ctx = await workspaceContext(db, space);
  const taken = new Set((await db.select({ name: skills.name }).from(skills).where(eq(skills.spaceId, space.id))).map((r) => r.name.toLowerCase()));
  for (const dir of dirs) {
    const mine = ownFiles(files, dirs, dir);
    const { manifest, problems } = readManifest(mine);
    if (problems.length) {
      out.skipped.push({ dir: dir || "(top)", why: problems.join("; ") });
      continue;
    }
    if (taken.has(manifest.name.toLowerCase())) {
      out.skipped.push({ dir: dir || "(top)", why: `the space already has a skill named ${manifest.name}` });
      continue;
    }
    taken.add(manifest.name.toLowerCase());
    const [skill] = await db
      .insert(skills)
      .values({ spaceId: space.id, sourceId: source.id, dir, name: manifest.name, description: manifest.description, category: manifest.category, agents: defaultAgents(manifest.category) })
      .returning();
    const [version] = await db
      .insert(skillVersions)
      .values({ skillId: skill!.id, version: manifest.version, origin: "install", status: "evaluating", ref: source.ref, commit: source.commit, files: mine, authorId: actor.memberId })
      .returning();
    const v = await reviewAndEvaluate(db, space, skill!, version!, actor, ctx);
    out.installed.push({ id: skill!.id, name: manifest.name, status: v.status });
  }
  return out;
}

/** Look for a newer release tag of a Git source; kept on the source for the screen's update banner. */
export async function checkUpstream(db: Db, source: SourceRow, git: GitFetcher): Promise<SourceRow> {
  if (source.kind !== "git" || !source.url || !source.ref) return source;
  const newer = newerTag(source.ref, await git.tags(source.url));
  const [out] = await db
    .update(skillSources)
    .set({ upstream: newer ? { ...newer, checkedAt: new Date().toISOString() } : null })
    .where(eq(skillSources.id, source.id))
    .returning();
  return out ?? source;
}

/** Fetch the newer tag of a Git source: a new version of each of its skills whose files changed, reviewed and
 * evaluated, while the live one stays pinned until its diff is reviewed and its evals pass. */
export async function fetchUpdate(db: Db, space: SpaceRef, source: SourceRow, git: GitFetcher, actor: Actor): Promise<{ updated: string[]; unchanged: string[]; skipped: { dir: string; why: string }[] }> {
  if (source.kind !== "git" || !source.url || !source.upstream) throw new HubError(409, "the source has no newer tag to fetch");
  const pinned = { ref: source.upstream.tag, commit: source.upstream.commit, kind: "tag" as const };
  const files = unwrap(await git.files(source.url, pinned));
  const rows = await db.select().from(skills).where(eq(skills.sourceId, source.id));
  const ctx = await workspaceContext(db, space);
  const out = { updated: [] as string[], unchanged: [] as string[], skipped: [] as { dir: string; why: string }[] };
  for (const skill of rows) {
    const [latest] = await db.select().from(skillVersions).where(eq(skillVersions.skillId, skill.id)).orderBy(desc(skillVersions.createdAt)).limit(1);
    const mine = ownFiles(files, findSkillDirs(files), skill.dir);
    const { manifest, problems } = readManifest(mine);
    if (problems.length || manifest.name !== skill.name) {
      out.skipped.push({ dir: skill.dir || "(top)", why: problems.join("; ") || `the folder now holds ${manifest.name}` });
      continue;
    }
    if (latest && diffFiles(latest.files, mine).length === 0) {
      out.unchanged.push(skill.name);
      continue;
    }
    const [version] = await db
      .insert(skillVersions)
      .values({ skillId: skill.id, version: manifest.version, origin: "update", status: "evaluating", ref: pinned.ref, commit: pinned.commit, files: mine, authorId: actor.memberId })
      .returning();
    await reviewAndEvaluate(db, space, skill, version!, actor, ctx);
    out.updated.push(skill.name);
  }
  return out;
}

/** The workspace's own source of a space, where the authoring tab's drafts live; made on first use. */
export async function workspaceSource(db: Db, spaceId: string, memberId: string): Promise<SourceRow> {
  const [found] = await db.select().from(skillSources).where(and(eq(skillSources.spaceId, spaceId), eq(skillSources.kind, "workspace"))).limit(1);
  if (found) return found;
  const [row] = await db.insert(skillSources).values({ spaceId, kind: "workspace", label: "Workspace", createdBy: memberId }).returning();
  return row!;
}

/** The space's library: its sources, and each skill with its newest version in short. */
export async function libraryOf(db: Db, spaceId: string) {
  const sources = await db.select().from(skillSources).where(eq(skillSources.spaceId, spaceId)).orderBy(asc(skillSources.createdAt));
  const rows = await db.select().from(skills).where(eq(skills.spaceId, spaceId)).orderBy(asc(skills.name));
  const versions = rows.length
    ? await db
        .select({
          id: skillVersions.id,
          skillId: skillVersions.skillId,
          version: skillVersions.version,
          origin: skillVersions.origin,
          status: skillVersions.status,
          evals: skillVersions.evals,
          compliance: skillVersions.compliance,
          createdAt: skillVersions.createdAt,
        })
        .from(skillVersions)
        .where(inArray(skillVersions.skillId, rows.map((r) => r.id)))
        .orderBy(desc(skillVersions.createdAt))
    : [];
  return {
    sources,
    skills: rows.map((s) => {
      const mine = versions.filter((v) => v.skillId === s.id);
      const short = (v: (typeof mine)[number] | undefined) =>
        v ? { id: v.id, version: v.version, origin: v.origin, status: v.status, passed: v.evals?.passed ?? 0, total: v.evals?.total ?? 0, score: v.evals?.score ?? null, blocked: v.compliance?.blocked ?? false } : null;
      return { ...s, live: short(mine.find((v) => v.id === s.liveVersionId)), latest: short(mine[0]) };
    }),
  };
}

/** A skill with its versions, newest first. */
export async function skillWithVersions(db: Db, id: string) {
  const [found] = await db
    .select({ skill: skills, source: skillSources, space: { id: spaces.id, slug: spaces.slug, name: spaces.name, hubProject: spaces.hubProject } })
    .from(skills)
    .innerJoin(skillSources, eq(skillSources.id, skills.sourceId))
    .innerJoin(spaces, eq(spaces.id, skills.spaceId))
    .where(eq(skills.id, id));
  if (!found) return null;
  const versions = await db.select().from(skillVersions).where(eq(skillVersions.skillId, id)).orderBy(desc(skillVersions.createdAt));
  return { ...found, versions };
}

/** The skills of the other spaces' crews do not change; this space's assignment keeps only crew roles. */
export const cleanAgents = (agents: string[]): CrewRole[] => [...new Set(agents)].filter((a): a is CrewRole => (CREW_ROLES as readonly string[]).includes(a));

/** The draft versions of a space in the authoring tab, newest first. */
export async function draftsOf(db: Db, spaceId: string) {
  return db
    .select({ skill: skills, version: skillVersions })
    .from(skillVersions)
    .innerJoin(skills, eq(skills.id, skillVersions.skillId))
    .where(and(eq(skills.spaceId, spaceId), eq(skillVersions.origin, "draft"), ne(skillVersions.status, "superseded")))
    .orderBy(desc(skillVersions.createdAt));
}

/** The files a draft is saved with: text only, SKILL.md required, the format's folders. */
export function draftFiles(files: { path: string; content: string }[]): SkillFile[] | string {
  const out: SkillFile[] = [];
  for (const f of files) {
    if (!/^(SKILL\.md|references\/[A-Za-z0-9._-]+\.md|evals\/evals\.json)$/.test(f.path)) return `${f.path} is not a file a draft can hold: SKILL.md, references/*.md or evals/evals.json`;
    out.push({ path: f.path, encoding: "utf8", content: f.content });
  }
  if (!out.some((f) => f.path === "SKILL.md")) return "a draft needs its SKILL.md";
  return out.sort((a, b) => (a.path < b.path ? -1 : 1));
}

export type Trial = NonNullable<VersionRow["trial"]>;

/** Try a draft on a real brief: one task run by the agent, with the draft as Compliance would send it, asking for
 * three options. */
export async function startTrial(space: SpaceRef, skill: SkillRow, files: SkillFile[], brief: string, agent: CrewRole, hub: HubCall): Promise<Trial> {
  if (!space.hubProject) return { taskId: null, state: "failed", brief, agent, output: null, error: "the space has no hub project to try the draft on" };
  const task = answerPrompt(skill.name, files, `${brief}\n\nGive three options, each under a line "### Option N".`);
  try {
    const taskId = await startRun(hub, space.hubProject, space.slug, agent, { task, title: `Skill trial: ${skill.name}`, input: { skill: skill.name, trial: true } });
    return taskId ? { taskId, state: "running", brief, agent, output: null, error: null } : { taskId: null, state: "failed", brief, agent, output: null, error: "blocked by the DLP policy" };
  } catch (e) {
    return { taskId: null, state: "failed", brief, agent, output: null, error: e instanceof HubError ? e.message : "the hub could not start the trial" };
  }
}

/** A trial read again from its task run. */
export async function refreshTrial(db: Db, space: SpaceRef, version: VersionRow, hub: HubCall): Promise<VersionRow> {
  const t = version.trial;
  if (!t || t.state !== "running" || !t.taskId || !space.hubProject) return version;
  const r = await readRun(hub, space.hubProject, t.taskId);
  if (!r || r.state === "running") return version;
  const trial: Trial = r.state === "done" ? { ...t, state: "done", output: r.output } : { ...t, state: "failed", error: `the task run ${r.raw}` };
  const [out] = await db.update(skillVersions).set({ trial, updatedAt: new Date() }).where(eq(skillVersions.id, version.id)).returning();
  return out ?? version;
}

/** The options of a trial's answer: the parts under "### Option N", or the whole answer as one. */
export function trialOptions(output: string | null): string[] {
  if (!output) return [];
  const parts = output.split(/^#{2,4}\s*Option\s*\d+[^\n]*$/im).map((p) => p.trim()).filter(Boolean);
  return parts.length > 1 ? parts.slice(-3) : [output.trim()];
}
