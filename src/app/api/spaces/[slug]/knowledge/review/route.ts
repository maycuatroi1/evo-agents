import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { actorOf } from "@/lib/access/store";
import { guardSpaceRow } from "@/lib/guard";
import { parseWindow } from "@/lib/knowledge/lifecycle";
import { reviewBrain, reviewItem } from "@/lib/knowledge/store";

const Body = z.discriminatedUnion("kind", [
  z.object({ kind: z.literal("brain"), action: z.enum(["submit", "approve", "reject", "discard"]) }),
  z.object({
    kind: z.enum(["layer", "doc", "drive", "pop"]),
    id: z.string().uuid(),
    action: z.enum(["submit", "approve", "reject", "expire", "window"]),
    validFrom: z.string().optional().nullable(),
    validUntil: z.string().optional().nullable(),
  }),
]);

// The review of the space's knowledge: a member sends a draft for review; the Creative Director (and the CMO) approves
// it, sends it back, retires it or sets its window. The checks of who may do what are in the lifecycle module.
export async function POST(req: Request, ctx: { params: Promise<{ slug: string }> }) {
  const guard = await guardSpaceRow(req, (await ctx.params).slug, "member");
  if (!guard.ok) return guard.response;
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const d = db();
  const actor = await actorOf(d, guard.session.login);
  const who = { memberId: actor.id, login: actor.login, name: actor.name, role: guard.role };
  const b = parsed.data;
  let out;
  if (b.kind === "brain") out = await reviewBrain(d, guard.space, b.action, who);
  else {
    let window = null;
    if (b.action === "window") {
      const w = parseWindow(b);
      if (!w.ok) return NextResponse.json({ error: w.error }, { status: 400 });
      window = { validFrom: w.validFrom, validUntil: w.validUntil };
    }
    out = await reviewItem(d, guard.space.id, b.kind, b.id, b.action, who, window);
  }
  if (!out.ok) return NextResponse.json({ error: out.error }, { status: out.status });
  return NextResponse.json(out);
}
