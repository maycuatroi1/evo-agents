import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { skills, skillVersions } from "@/db/schema";
import { refuseWithout } from "@/lib/access/guard";
import { memberId } from "@/lib/create/store";
import { clusterSignals } from "@/lib/curator/loop";
import { attribute } from "@/lib/curator/history";
import { captureSignals } from "@/lib/curator/store";
import { loadBrain } from "@/lib/brain/store";
import { CREW_ROLES } from "@/lib/crew/roles";
import { guardSpaceRow } from "@/lib/guard";
import { blankDraft, draftFromHistory } from "@/lib/skills/curator";
import { RESERVED_NAMES, SKILL_NAME } from "@/lib/skills/format";
import { draftsOf, workspaceSource } from "@/lib/skills/store";

// The authoring tab of a space: the drafts in progress, and a new one, either the Curator's from what review kept
// sending back about one crew agent in the space's history, or blank. A draft goes through Compliance and its evals,
// then a Creative Director approves it before any agent uses it.

const Body = z.discriminatedUnion("mode", [
  z.object({ mode: z.literal("curator"), agent: z.enum(CREW_ROLES) }),
  z.object({ mode: z.literal("blank"), name: z.string().trim().min(1).max(100), description: z.string().trim().min(10).max(1000), agent: z.enum(CREW_ROLES) }),
]);

export async function GET(req: Request, ctx: { params: Promise<{ slug: string }> }) {
  const guard = await guardSpaceRow(req, (await ctx.params).slug, "viewer");
  if (!guard.ok) return guard.response;
  const rows = await draftsOf(db(), guard.space.id);
  return NextResponse.json({ drafts: rows.map((r) => ({ skill: r.skill, version: r.version })), role: guard.role });
}

export async function POST(req: Request, ctx: { params: Promise<{ slug: string }> }) {
  const guard = await guardSpaceRow(req, (await ctx.params).slug, "member");
  if (!guard.ok) return guard.response;
  const refused = await refuseWithout(guard.session, "skill", `${guard.space.name}: draft a skill`);
  if (refused) return refused;
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const d = db();
  const me = await memberId(d, guard.session.login);
  if (!me) return NextResponse.json({ error: "not a member of this workspace" }, { status: 403 });
  const body = parsed.data;
  let draft;
  if (body.mode === "curator") {
    const brain = await loadBrain(d, guard.space);
    const signals = await captureSignals(d, guard.space.id, null);
    draft = draftFromHistory(guard.space, body.agent, attribute(clusterSignals(signals, brain.banned), signals));
    if (!draft) return NextResponse.json({ error: "the history holds no repeated review note about this agent yet" }, { status: 422 });
  } else {
    if (!SKILL_NAME.test(body.name) || RESERVED_NAMES.includes(body.name.toLowerCase())) return NextResponse.json({ error: "a skill name is letters, digits, dots, dashes and underscores" }, { status: 400 });
    draft = blankDraft(guard.space, body.name, body.description);
  }
  const source = await workspaceSource(d, guard.space.id, me);
  const [skill] = await d
    .insert(skills)
    .values({ spaceId: guard.space.id, sourceId: source.id, name: draft.name, description: draft.description, category: body.agent === "compliance" ? "compliance" : "content", agents: [body.agent] })
    .onConflictDoNothing()
    .returning();
  if (!skill) return NextResponse.json({ error: `the space already has a skill named ${draft.name}` }, { status: 409 });
  const [version] = await d.insert(skillVersions).values({ skillId: skill.id, version: "0.1.0", origin: "draft", status: "draft", files: draft.files, authorId: me }).returning();
  return NextResponse.json({ skill, version, notes: draft.notes, patterns: draft.patterns }, { status: 201 });
}
