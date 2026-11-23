import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { deliverableVersions } from "@/db/schema";
import { FORMAT_KEYS, gateOf } from "@/lib/create/flow";
import { nextVersion } from "@/lib/create/proofing";
import { angleTotal, memberId, versionsOf } from "@/lib/create/store";
import { guardCampaign } from "@/lib/guard";

const Body = z
  .object({
    format: z.enum(FORMAT_KEYS),
    body: z.string().max(64_000).optional(),
    assetId: z.string().uuid().optional(),
    note: z.string().max(500).optional(),
  })
  .refine((b) => b.body !== undefined || b.assetId !== undefined, "a version needs a body or an asset");

// A new version of a deliverable is production work: the Execute gate holds here as on the step itself.
export async function POST(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const guard = await guardCampaign(req, (await ctx.params).id, "member");
  if (!guard.ok) return guard.response;
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const d = db();
  const gate = gateOf("execute", await angleTotal(d, guard.campaign.id));
  if (gate.locked) return NextResponse.json({ error: gate.reason }, { status: 423 });
  const me = await memberId(d, guard.session.login);
  if (!me) return NextResponse.json({ error: "unknown member" }, { status: 403 });
  const version = nextVersion(await versionsOf(d, guard.campaign.id));
  const [row] = await d
    .insert(deliverableVersions)
    .values({ campaignId: guard.campaign.id, version, createdBy: me, ...parsed.data })
    .returning({ id: deliverableVersions.id, version: deliverableVersions.version });
  return NextResponse.json(row, { status: 201 });
}
