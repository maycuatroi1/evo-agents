import { NextResponse } from "next/server";
import { and, eq } from "drizzle-orm";
import { z } from "zod";
import { db } from "@/db/client";
import { skills, skillVersions } from "@/db/schema";
import { refuseWithout } from "@/lib/access/guard";
import { reapplyCrewModels } from "@/lib/connectors/crew-sync";
import { memberId } from "@/lib/create/store";
import { CREW_ROLES } from "@/lib/crew/roles";
import { guardSpaceRow } from "@/lib/guard";
import { HubError } from "@/lib/hub";
import { hubAs } from "@/lib/hub-as";
import { namesOf } from "@/lib/rules/flow";
import { review } from "@/lib/skills/compliance";
import { diffFiles } from "@/lib/skills/diff";
import { readManifest } from "@/lib/skills/format";
import { CD_ACTIONS, NEEDED, SKILL_ACTIONS, skillRefusal } from "@/lib/skills/model";
import { cleanAgents, draftFiles, goLive, refreshTrial, refreshVersion, reviewAndEvaluate, skillWithVersions, startTrial, trialOptions, workspaceContext } from "@/lib/skills/store";
import { currentSession } from "@/lib/session";

// One skill of a space's library. A view reads the evals and the trial of its newest version again while they run on
// the hub. A writer with the skill permission turns a version that passed on (an upstream update only after its diff
// was reviewed), turns the skill off, or assigns it to crew agents; each of those writes the crew's skill axis on the
// hub again. A draft of the authoring tab is edited, tried on a brief and sent to Compliance and its evals; then a
// Creative Director approves it, and only then it goes live, or sends it back.

const Body = z.object({
  action: z.enum(SKILL_ACTIONS),
  versionId: z.string().uuid().optional(),
  agents: z.array(z.enum(CREW_ROLES)).max(CREW_ROLES.length).optional(),
  files: z.array(z.object({ path: z.string().max(200), content: z.string().max(200_000) })).min(1).max(20).optional(),
  brief: z.string().trim().min(10).max(4000).optional(),
  agent: z.enum(CREW_ROLES).optional(),
  note: z.string().trim().max(2000).optional(),
});

async function load(id: string) {
  if (!/^[0-9a-f-]{36}$/.test(id)) return null;
  return skillWithVersions(db(), id);
}

type Loaded = NonNullable<Awaited<ReturnType<typeof load>>>;

function view(found: Loaded, names: Record<string, string>, role: string, crew?: unknown) {
  const live = found.versions.find((v) => v.id === found.skill.liveVersionId) ?? null;
  const latest = found.versions[0] ?? null;
  const diff = latest && live && latest.id !== live.id && latest.origin === "update" ? diffFiles(live.files, latest.files) : null;
  return {
    skill: found.skill,
    source: found.source,
    versions: found.versions.map((v) => ({
      ...v,
      manifest: readManifest(v.reviewed ?? v.files).manifest,
      author: v.authorId ? (names[v.authorId] ?? null) : null,
      approver: v.approvedBy ? (names[v.approvedBy] ?? null) : null,
      diffReviewer: v.diffReviewedBy ? (names[v.diffReviewedBy] ?? null) : null,
      options: trialOptions(v.trial?.output ?? null),
    })),
    diff,
    role,
    sandbox: !found.space.hubProject,
    ...(crew ? { crew } : {}),
  };
}

const people = (found: Loaded) => namesOf(db(), found.versions.flatMap((v) => [v.authorId, v.approvedBy, v.diffReviewedBy]));

export async function GET(req: Request, ctx: { params: Promise<{ id: string }> }) {
  if (!(await currentSession())) return NextResponse.json({ error: "not signed in" }, { status: 401 });
  const found = await load((await ctx.params).id);
  if (!found) return NextResponse.json({ error: "no such skill" }, { status: 404 });
  const guard = await guardSpaceRow(req, found.space.slug, "viewer");
  if (!guard.ok) return guard.response;
  const latest = found.versions[0];
  if (latest && guard.space.hubProject && guard.role !== "viewer") {
    const hub = hubAs(guard.session.token);
    let v = await refreshVersion(db(), guard.space, found.skill, latest, { memberId: "", hub });
    v = await refreshTrial(db(), guard.space, v, hub);
    found.versions[0] = v;
  }
  return NextResponse.json(view(found, await people(found), guard.role));
}

export async function POST(req: Request, ctx: { params: Promise<{ id: string }> }) {
  if (!(await currentSession())) return NextResponse.json({ error: "not signed in" }, { status: 401 });
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const found = await load((await ctx.params).id);
  if (!found) return NextResponse.json({ error: "no such skill" }, { status: 404 });
  const { action } = parsed.data;
  const guard = await guardSpaceRow(req, found.space.slug, NEEDED[action]);
  if (!guard.ok) return guard.response;
  const { skill } = found;
  // The permission profile's skill switch covers installing and changing skills, not a Creative Director's review.
  if (!CD_ACTIONS.includes(action)) {
    const refused = await refuseWithout(guard.session, "skill", `${guard.space.name}: ${action} ${skill.name}`);
    if (refused) return refused;
  }
  const version = parsed.data.versionId ? found.versions.find((v) => v.id === parsed.data.versionId) : null;
  if (parsed.data.versionId && !version) return NextResponse.json({ error: "no such version of the skill" }, { status: 404 });
  const why = skillRefusal(skill, version ?? null, action, guard.role);
  if (why) return NextResponse.json({ error: why }, { status: guard.role === "viewer" ? 403 : 409 });
  const d = db();
  const me = await memberId(d, guard.session.login);
  if (!me) return NextResponse.json({ error: "not a member of this workspace" }, { status: 403 });
  const hub = guard.space.hubProject ? hubAs(guard.session.token) : null;
  const actor = { memberId: me, hub };
  const moved = () => NextResponse.json({ error: "the skill moved: reload" }, { status: 409 });
  const still = version ? and(eq(skillVersions.id, version.id), eq(skillVersions.status, version.status)) : undefined;
  const again = async (crew?: unknown) => {
    const next = (await load(skill.id))!;
    return NextResponse.json(view(next, await people(next), guard.role, crew));
  };
  // The crew's skill axis on the hub follows what is on and assigned; a hub that says no leaves Apply to do by hand.
  const resync = async () => (hub ? reapplyCrewModels(d, hub, guard.space.id) : null);

  try {
    switch (action) {
      case "enable": {
        if (version && version.status !== "live") await goLive(d, guard.space, skill, version, actor, found.source);
        else {
          const [row] = await d.update(skills).set({ status: "enabled", updatedAt: new Date() }).where(and(eq(skills.id, skill.id), eq(skills.status, skill.status))).returning();
          if (!row) return moved();
        }
        return again(await resync());
      }
      case "disable": {
        const [row] = await d.update(skills).set({ status: "off", updatedAt: new Date() }).where(and(eq(skills.id, skill.id), eq(skills.status, "enabled"))).returning();
        if (!row) return moved();
        return again(await resync());
      }
      case "assign": {
        const agents = cleanAgents(parsed.data.agents ?? []);
        await d.update(skills).set({ agents, updatedAt: new Date() }).where(eq(skills.id, skill.id));
        return again(skill.status === "enabled" ? await resync() : undefined);
      }
      case "review_diff": {
        const [row] = await d.update(skillVersions).set({ diffReviewedBy: me, diffReviewedAt: new Date(), updatedAt: new Date() }).where(still).returning();
        return row ? again() : moved();
      }
      case "edit": {
        const files = draftFiles(parsed.data.files ?? []);
        if (typeof files === "string") return NextResponse.json({ error: files }, { status: 400 });
        const { manifest, problems } = readManifest(files);
        if (problems.length) return NextResponse.json({ error: problems.join("; ") }, { status: 400 });
        if (manifest.name !== skill.name) return NextResponse.json({ error: `the skill's name stays ${skill.name}` }, { status: 400 });
        const [row] = await d
          .update(skillVersions)
          .set({ files, version: manifest.version, status: "draft", compliance: null, reviewed: null, evals: null, note: null, updatedAt: new Date() })
          .where(still)
          .returning();
        if (!row) return moved();
        await d.update(skills).set({ description: manifest.description, category: manifest.category, updatedAt: new Date() }).where(eq(skills.id, skill.id));
        return again();
      }
      case "try": {
        if (!parsed.data.brief) return NextResponse.json({ error: "give the brief to try the draft on" }, { status: 400 });
        if (!hub) return NextResponse.json({ error: "the space has no hub project to try the draft on" }, { status: 409 });
        const checked = review(version!.files, await workspaceContext(d, guard.space));
        if (checked.blocked) return NextResponse.json({ error: "Compliance blocks this draft as it is: send it to see why" }, { status: 409 });
        const trial = await startTrial(guard.space, skill, checked.files, parsed.data.brief, parsed.data.agent ?? skill.agents[0] ?? "copywriter", hub);
        const [row] = await d.update(skillVersions).set({ trial, updatedAt: new Date() }).where(still).returning();
        return row ? again() : moved();
      }
      case "send": {
        const [row] = await d.update(skillVersions).set({ status: "evaluating", note: null, updatedAt: new Date() }).where(still).returning();
        if (!row) return moved();
        await reviewAndEvaluate(d, guard.space, skill, row, actor);
        return again();
      }
      case "approve": {
        await goLive(d, guard.space, skill, version!, actor, found.source, me);
        return again(await resync());
      }
      case "reject": {
        const [row] = await d.update(skillVersions).set({ status: "rejected", note: parsed.data.note ?? null, updatedAt: new Date() }).where(still).returning();
        return row ? again() : moved();
      }
    }
  } catch (e) {
    if (e instanceof HubError) return NextResponse.json({ error: e.message }, { status: e.status === 409 ? 409 : 502 });
    throw e;
  }
}
