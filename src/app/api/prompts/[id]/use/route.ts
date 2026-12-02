import { and, eq, sql } from "drizzle-orm";
import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { campaigns, popPrompts, promptUses, spaces } from "@/db/schema";
import { memberId } from "@/lib/create/store";
import { guardSpace } from "@/lib/guard";
import { composePop } from "@/lib/pop/library";
import { exclusionOf } from "@/lib/knowledge/lifecycle";
import { currentSession } from "@/lib/session";

const Body = z.object({ campaignId: z.string().uuid().optional() });

/** Use a template: count the reuse, note the campaign it went to, and give back the prompt it makes. */
export async function POST(req: Request, ctx: { params: Promise<{ id: string }> }) {
  if (!(await currentSession())) return NextResponse.json({ error: "not signed in" }, { status: 401 });
  const id = (await ctx.params).id;
  const parsed = Body.safeParse(await req.json().catch(() => ({})));
  if (!parsed.success || !/^[0-9a-f-]{36}$/.test(id)) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const d = db();
  const [prompt] = await d
    .select({
      id: popPrompts.id,
      spaceId: popPrompts.spaceId,
      space: spaces.slug,
      purpose: popPrompts.purpose,
      organizationContext: popPrompts.organizationContext,
      promptDetail: popPrompts.promptDetail,
      status: popPrompts.status,
      validFrom: popPrompts.validFrom,
      validUntil: popPrompts.validUntil,
    })
    .from(popPrompts)
    .innerJoin(spaces, eq(spaces.id, popPrompts.spaceId))
    .where(eq(popPrompts.id, id));
  if (!prompt) return NextResponse.json({ error: "no such template" }, { status: 404 });
  const guard = await guardSpace(req, prompt.space, "member");
  if (!guard.ok) return guard.response;
  // Only an approved version inside its window is used: a draft waits for the Creative Director.
  const leftOut = exclusionOf(prompt);
  if (leftOut) return NextResponse.json({ error: `this version is not usable: ${leftOut.replace("_", " ")}`, code: leftOut }, { status: 409 });
  const { campaignId } = parsed.data;
  if (campaignId) {
    const [c] = await d
      .select({ id: campaigns.id })
      .from(campaigns)
      .where(and(eq(campaigns.id, campaignId), eq(campaigns.spaceId, prompt.spaceId)));
    if (!c) return NextResponse.json({ error: "no such campaign in this space" }, { status: 404 });
  }
  const me = await memberId(d, guard.session.login);
  if (!me) return NextResponse.json({ error: "unknown member" }, { status: 403 });
  await d.transaction(async (tx) => {
    await tx.update(popPrompts).set({ reuseCount: sql`${popPrompts.reuseCount} + 1` }).where(eq(popPrompts.id, prompt.id));
    await tx.insert(promptUses).values({ promptId: prompt.id, campaignId: campaignId ?? null, memberId: me });
  });
  return NextResponse.json({ text: composePop(prompt) });
}
