import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { campaignView } from "@/lib/create/store";
import { guardCampaign } from "@/lib/guard";

export async function GET(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const guard = await guardCampaign(req, (await ctx.params).id, "viewer");
  if (!guard.ok) return guard.response;
  return NextResponse.json(await campaignView(db(), guard.campaign), { headers: { "Cache-Control": "no-store" } });
}
