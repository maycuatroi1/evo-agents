import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { BRIEF_FORMATS, KEY_MESSAGE_DOC, briefDoc, parseDesignBrief, parseKeyMessage } from "@/lib/create/direction";
import { alignedKeyMessageBody, saveDoc } from "@/lib/create/direction-store";
import { gateOf, type FormatKey } from "@/lib/create/flow";
import { angleState, memberId } from "@/lib/create/store";
import { guardCampaign } from "@/lib/guard";

const Body = z.discriminatedUnion("doc", [
  z.object({ doc: z.literal("key-message"), body: z.string().max(20_000), note: z.string().max(500).optional() }),
  z.object({ doc: z.literal("brief"), format: z.enum(BRIEF_FORMATS as [FormatKey, ...FormatKey[]]), body: z.string().max(20_000), note: z.string().max(500).optional() }),
]);

// A person's new version of the key message or of the design brief of a format: the Translate step's gate holds, the
// document must say what makes it one (a main message, a goal or a layout), and a key message of a campaign with an
// IMC plan keeps the plan's channels. Pins go on the version as on any other (POST /api/versions/{id}/pins).
export async function POST(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const guard = await guardCampaign(req, (await ctx.params).id, "member");
  if (!guard.ok) return guard.response;
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const d = db();
  const angle = await angleState(d, guard.campaign.id);
  const gate = gateOf("translate", angle.total, angle.approved);
  if (gate.locked) return NextResponse.json({ error: gate.reason }, { status: 423 });
  const me = await memberId(d, guard.session.login);
  if (!me) return NextResponse.json({ error: "unknown member" }, { status: 403 });
  const b = parsed.data;
  if (b.doc === "key-message") {
    if (!parseKeyMessage(b.body)) return NextResponse.json({ error: "a key message needs a main message" }, { status: 422 });
    const body = await alignedKeyMessageBody(d, guard.campaign.id, b.body);
    const saved = await saveDoc(d, guard.campaign.id, me, KEY_MESSAGE_DOC, body, b.note);
    return saved.ok ? NextResponse.json({ id: saved.id, version: saved.version }, { status: 201 }) : NextResponse.json({ error: saved.error }, { status: saved.status });
  }
  if (!parseDesignBrief(b.body, b.format)) return NextResponse.json({ error: "a design brief needs a goal or a layout" }, { status: 422 });
  const saved = await saveDoc(d, guard.campaign.id, me, briefDoc(b.format), b.body, b.note);
  return saved.ok ? NextResponse.json({ id: saved.id, version: saved.version }, { status: 201 }) : NextResponse.json({ error: saved.error }, { status: saved.status });
}
