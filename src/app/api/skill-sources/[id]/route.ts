import { NextResponse } from "next/server";
import { eq } from "drizzle-orm";
import { z } from "zod";
import { db } from "@/db/client";
import { skillSources, spaces } from "@/db/schema";
import { refuseWithout } from "@/lib/access/guard";
import { memberId } from "@/lib/create/store";
import { guardSpaceRow } from "@/lib/guard";
import { hubAs } from "@/lib/hub-as";
import { HubError } from "@/lib/hub";
import { SourceError, sources } from "@/lib/skills/git";
import { checkUpstream, fetchUpdate } from "@/lib/skills/store";
import { currentSession } from "@/lib/session";

// A Git source of skills: look for a newer release tag, or fetch it. Fetching makes a new version of each skill whose
// files changed, reviewed and evaluated; the live versions stay pinned until each diff is reviewed and passes.

const Body = z.object({ action: z.enum(["check", "fetch"]) });

export async function POST(req: Request, ctx: { params: Promise<{ id: string }> }) {
  if (!(await currentSession())) return NextResponse.json({ error: "not signed in" }, { status: 401 });
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const id = (await ctx.params).id;
  if (!/^[0-9a-f-]{36}$/.test(id)) return NextResponse.json({ error: "no such source" }, { status: 404 });
  const [found] = await db().select({ source: skillSources, slug: spaces.slug }).from(skillSources).innerJoin(spaces, eq(spaces.id, skillSources.spaceId)).where(eq(skillSources.id, id));
  if (!found) return NextResponse.json({ error: "no such source" }, { status: 404 });
  const guard = await guardSpaceRow(req, found.slug, "member");
  if (!guard.ok) return guard.response;
  const refused = await refuseWithout(guard.session, "skill", `${guard.space.name}: ${parsed.data.action} ${found.source.label}`);
  if (refused) return refused;
  if (found.source.kind !== "git") return NextResponse.json({ error: "only a Git source has upstream versions" }, { status: 409 });
  const d = db();
  const me = await memberId(d, guard.session.login);
  if (!me) return NextResponse.json({ error: "not a member of this workspace" }, { status: 403 });
  try {
    if (parsed.data.action === "check") return NextResponse.json({ source: await checkUpstream(d, found.source, sources.git) });
    const out = await fetchUpdate(d, guard.space, found.source, sources.git, { memberId: me, hub: guard.space.hubProject ? hubAs(guard.session.token) : null });
    return NextResponse.json(out);
  } catch (e) {
    if (e instanceof SourceError) return NextResponse.json({ error: e.message }, { status: 422 });
    if (e instanceof HubError) return NextResponse.json({ error: e.message }, { status: e.status === 409 ? 409 : 502 });
    throw e;
  }
}
