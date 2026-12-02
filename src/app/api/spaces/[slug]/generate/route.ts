import { NextResponse } from "next/server";
import { and, eq } from "drizzle-orm";
import { z } from "zod";
import { db } from "@/db/client";
import { campaigns } from "@/db/schema";
import { guardSpaceRow } from "@/lib/guard";
import { bucket } from "@/lib/dam/bucket";
import { callAnswer, failure, hubAs, memberIdOf } from "@/lib/connectors/http-api";
import { serviceDeps } from "@/lib/connectors/jobs";
import { DATA_LEVELS, highestLevel, SPACE_LEVEL, slotById } from "@/lib/connectors/registry";
import { governedCall } from "@/lib/connectors/service";
import { refuseWithout } from "@/lib/access/guard";
import { CHANNELS } from "@/lib/assets/rights";
import { aiClosed } from "@/lib/tenant/approval";

const Body = z.object({
  slot: z.string().min(1).max(60),
  prompt: z.string().trim().min(1).max(4000),
  /** A caller may say its prompt carries more than the space level, never less. */
  level: z.enum(DATA_LEVELS).optional(),
  campaign: z.string().uuid().optional(),
  aspectRatio: z.enum(["16:9", "9:16", "1:1", "4:5"]).optional(),
  durationS: z.number().int().min(1).max(60).optional(),
  voice: z.string().min(1).max(80).optional(),
  imageUrl: z.string().url().startsWith("https://").max(2000).optional(),
  /** Where the result goes out: an input asset whose usage rights do not cover it refuses the call. */
  channel: z.enum(CHANNELS).optional(),
  region: z.string().trim().toLowerCase().min(2).max(60).optional(),
});

// An agent's media call through its route: DLP inspection, the gate, the primary or its fallback, the result as an
// asset of the space. A long job answers 202 with its id; its progress goes to the campaign thread.
export async function POST(req: Request, ctx: { params: Promise<{ slug: string }> }) {
  const closed = await aiClosed();
  if (closed) return closed;
  const guard = await guardSpaceRow(req, (await ctx.params).slug, "member");
  if (!guard.ok) return guard.response;
  const refused = await refuseWithout(guard.session, "connector", `${guard.space.name}: generate`);
  if (refused) return refused;
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const { slot, prompt, level, campaign, channel, region, ...request } = parsed.data;
  const s = slotById(slot);
  if (!s || s.capability === "language") return NextResponse.json({ error: "a language task runs on the hub" }, { status: 400 });
  const d = db();
  if (campaign) {
    const [row] = await d.select({ id: campaigns.id }).from(campaigns).where(and(eq(campaigns.id, campaign), eq(campaigns.spaceId, guard.space.id)));
    if (!row) return NextResponse.json({ error: "no such campaign" }, { status: 404 });
  }
  const memberId = await memberIdOf(d, guard.session.login);
  if (!memberId) return NextResponse.json({ error: "no member" }, { status: 409 });
  try {
    const out = await governedCall(serviceDeps(d, bucket, hubAs(guard.session.token)), {
      slot,
      spaceId: guard.space.id,
      hubProject: guard.space.hubProject,
      campaignId: campaign ?? null,
      prompt,
      level: highestLevel(level ?? SPACE_LEVEL, SPACE_LEVEL),
      request,
      channel: channel ?? null,
      region: region ?? null,
      login: guard.session.login,
      memberId,
    });
    return callAnswer(out);
  } catch (e) {
    return failure(e);
  }
}
