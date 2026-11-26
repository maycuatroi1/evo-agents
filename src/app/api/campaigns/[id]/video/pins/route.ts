import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { memberId } from "@/lib/create/store";
import { guardCampaign } from "@/lib/guard";
import { addPin, ensureCut, resolvePin } from "@/lib/video/store";
import { PinBody } from "@/lib/video/timeline";

// Notes pinned at a second of the cut: POST adds one at the playhead, PATCH resolves or reopens one.

export async function POST(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const guard = await guardCampaign(req, (await ctx.params).id, "member");
  if (!guard.ok) return guard.response;
  const parsed = PinBody.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const d = db();
  const me = await memberId(d, guard.session.login);
  if (!me) return NextResponse.json({ error: "not a member" }, { status: 403 });
  const cut = await ensureCut(d, guard.campaign, me);
  const id = await addPin(d, cut.id, { timeMs: parsed.data.timeMs, body: parsed.data.body, memberId: me });
  return NextResponse.json({ id }, { status: 201 });
}

const Resolve = z.object({ pinId: z.string().uuid(), resolved: z.boolean() });

export async function PATCH(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const guard = await guardCampaign(req, (await ctx.params).id, "member");
  if (!guard.ok) return guard.response;
  const parsed = Resolve.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const d = db();
  const me = await memberId(d, guard.session.login);
  if (!me) return NextResponse.json({ error: "not a member" }, { status: 403 });
  const cut = await ensureCut(d, guard.campaign, me);
  if (!(await resolvePin(d, cut.id, parsed.data.pinId, parsed.data.resolved))) return NextResponse.json({ error: "no such pin" }, { status: 404 });
  return NextResponse.json({ ok: true });
}
