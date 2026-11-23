import { eq } from "drizzle-orm";
import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { deliverableVersions, reviewPins } from "@/db/schema";
import { PinInput } from "@/lib/create/proofing";
import { memberId } from "@/lib/create/store";
import { guardCampaign } from "@/lib/guard";
import { currentSession } from "@/lib/session";

export async function POST(req: Request, ctx: { params: Promise<{ id: string }> }) {
  if (!(await currentSession())) return NextResponse.json({ error: "not signed in" }, { status: 401 });
  const id = (await ctx.params).id;
  if (!/^[0-9a-f-]{36}$/.test(id)) return NextResponse.json({ error: "no such version" }, { status: 404 });
  const d = db();
  const [version] = await d
    .select({ id: deliverableVersions.id, campaignId: deliverableVersions.campaignId })
    .from(deliverableVersions)
    .where(eq(deliverableVersions.id, id));
  if (!version) return NextResponse.json({ error: "no such version" }, { status: 404 });
  const guard = await guardCampaign(req, version.campaignId, "member");
  if (!guard.ok) return guard.response;
  const parsed = PinInput.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad pin" }, { status: 400 });
  const me = await memberId(d, guard.session.login);
  if (!me) return NextResponse.json({ error: "unknown member" }, { status: 403 });
  const pin = parsed.data;
  const [row] = await d
    .insert(reviewPins)
    .values({
      versionId: version.id,
      kind: pin.kind,
      body: pin.body,
      createdBy: me,
      ...(pin.kind === "frame" ? { x: pin.x, y: pin.y } : { timeMs: pin.timeMs }),
    })
    .returning({ id: reviewPins.id });
  return NextResponse.json(row, { status: 201 });
}
