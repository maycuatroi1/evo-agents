import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { isUniqueViolation } from "@/db/errors";
import { popPrompts } from "@/db/schema";
import { memberId } from "@/lib/create/store";
import { guardSpaceRow } from "@/lib/guard";
import { nextPopVersion, PopInput, searchLibrary } from "@/lib/pop/library";
import { teamsOf, templatesOf } from "@/lib/pop/store";

type Ctx = { params: Promise<{ slug: string }> };

/** One page of the space's library, latest versions only: ?q= words, ?sop=, ?team=, ?page=. */
export async function GET(req: Request, ctx: Ctx) {
  const guard = await guardSpaceRow(req, (await ctx.params).slug, "viewer");
  if (!guard.ok) return guard.response;
  const p = new URL(req.url).searchParams;
  const d = db();
  const result = searchLibrary(await templatesOf(d, guard.space.id), {
    q: p.get("q") ?? undefined,
    sop: p.get("sop") || undefined,
    team: p.get("team") || undefined,
    page: Number(p.get("page") ?? 1) || 1,
  });
  return NextResponse.json({ ...result, teams: await teamsOf(d, guard.space.id), role: guard.role });
}

/** A new template, or the next version of one: a version is never changed after it is written. */
export async function POST(req: Request, ctx: Ctx) {
  const guard = await guardSpaceRow(req, (await ctx.params).slug, "member");
  if (!guard.ok) return guard.response;
  const parsed = PopInput.extend({ note: z.string().trim().max(500).optional() }).safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: parsed.error.issues[0]?.message ?? "bad request" }, { status: 400 });
  const d = db();
  const me = await memberId(d, guard.session.login);
  if (!me) return NextResponse.json({ error: "unknown member" }, { status: 403 });
  for (let attempt = 0; ; attempt++) {
    const version = nextPopVersion(await templatesOf(d, guard.space.id), parsed.data.slug);
    try {
      const [row] = await d
        .insert(popPrompts)
        // A new version is a draft: it is used once the Creative Director approves it.
        .values({ spaceId: guard.space.id, ...parsed.data, version, status: "draft", createdBy: me })
        .returning({ id: popPrompts.id, slug: popPrompts.slug, version: popPrompts.version });
      return NextResponse.json(row, { status: 201 });
    } catch (e) {
      if (attempt > 0 || !isUniqueViolation(e)) throw e;
    }
  }
}
