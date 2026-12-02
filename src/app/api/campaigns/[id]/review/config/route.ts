import { NextResponse } from "next/server";
import { eq } from "drizzle-orm";
import { db } from "@/db/client";
import { campaigns } from "@/db/schema";
import { actorOf, audit } from "@/lib/access/store";
import { guardCampaign } from "@/lib/guard";
import { patchFromBody } from "@/lib/review/configure";
import { GATE_CATALOGUE } from "@/lib/review/gates";
import { reviewConfigOf, settleStatus } from "@/lib/review/store";

type Ctx = { params: Promise<{ id: string }> };

/** The campaign's chain and gates, where each comes from, and the gate catalogue. */
export async function GET(req: Request, ctx: Ctx) {
  const guard = await guardCampaign(req, (await ctx.params).id, "viewer");
  if (!guard.ok) return guard.response;
  return NextResponse.json({ config: await reviewConfigOf(db(), guard.campaign.id), catalogue: GATE_CATALOGUE, role: guard.role });
}

// A campaign of its own: the Creative Director and the CMO set its chain or its gates over its space's; null goes back
// to the space's. An open round on the old chain starts again from the first level. Audited.
export async function PUT(req: Request, ctx: Ctx) {
  const guard = await guardCampaign(req, (await ctx.params).id, "creative_director");
  if (!guard.ok) return guard.response;
  const d = db();
  const [row] = await d.select({ stored: campaigns.reviewConfig }).from(campaigns).where(eq(campaigns.id, guard.campaign.id));
  const got = await patchFromBody(d, req, row?.stored ?? null);
  if (!got.ok) return got.response;
  await d.update(campaigns).set({ reviewConfig: got.patch }).where(eq(campaigns.id, guard.campaign.id));
  await settleStatus(d, guard.campaign);
  const actor = await actorOf(d, guard.session.login);
  await audit(d, { actor: { login: actor.login, name: actor.name }, category: "access", action: "campaign.review_config", target: guard.campaign.title, result: "ok", detail: { campaign: guard.campaign.id, levels: got.patch?.chain?.length ?? null, gates: got.patch?.gates ?? null } });
  return NextResponse.json({ config: await reviewConfigOf(d, guard.campaign.id) });
}
