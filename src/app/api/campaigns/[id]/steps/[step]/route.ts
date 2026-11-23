import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { STEP_KEYS, gateOf, scoreTotal } from "@/lib/create/flow";
import { angleTotal, saveStep } from "@/lib/create/store";
import { guardCampaign } from "@/lib/guard";

const Body = z.object({ payload: z.record(z.string(), z.unknown()) });

// Saving a step is where the 28/35 gate holds: Translate and Execute refuse a save (423) while the Angle is under it.
export async function PUT(req: Request, ctx: { params: Promise<{ id: string; step: string }> }) {
  const { id, step: raw } = await ctx.params;
  const guard = await guardCampaign(req, id, "member");
  if (!guard.ok) return guard.response;
  const step = z.enum(STEP_KEYS).safeParse(raw);
  if (!step.success) return NextResponse.json({ error: "no such step" }, { status: 404 });
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success || JSON.stringify(parsed.data.payload).length > 64_000) {
    return NextResponse.json({ error: "bad request" }, { status: 400 });
  }
  const d = db();
  const gate = gateOf(step.data, await angleTotal(d, id));
  if (gate.locked) return NextResponse.json({ error: gate.reason }, { status: 423 });
  const score = step.data === "angle" ? scoreTotal(parsed.data.payload.scores as Record<string, unknown>) : null;
  await saveStep(d, id, step.data, parsed.data.payload, score);
  return NextResponse.json({ ok: true, score });
}
