import { and, eq } from "drizzle-orm";
import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { creativeSteps } from "@/db/schema";
import { STEP_KEYS, gateOf, scoreTotal } from "@/lib/create/flow";
import { nextAnglePayload } from "@/lib/create/angle";
import { angleState, saveStep } from "@/lib/create/store";
import { guardCampaign } from "@/lib/guard";
import { deskStoreFor } from "@/lib/thread/campaign";
import { displayName, recordSafely, stepSavedEvents } from "@/lib/thread/record";

const Body = z.object({ payload: z.record(z.string(), z.unknown()) });

// Saving a step is where the 28/35 gate holds: Translate and Execute refuse a save (423) while the Angle is under it
// or no one allowed to sign approved its current version.
// A saved step moves the campaign thread to it (a STEP event) and shows the angle's options, choice and scorecard.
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
  const angle = await angleState(d, id);
  const gate = gateOf(step.data, angle.total, angle.approved);
  if (gate.locked) return NextResponse.json({ error: gate.reason }, { status: 423 });
  const score = step.data === "angle" ? scoreTotal(parsed.data.payload.scores as Record<string, unknown>) : null;
  const [before] = await d
    .select({ payload: creativeSteps.payload })
    .from(creativeSteps)
    .where(and(eq(creativeSteps.campaignId, id), eq(creativeSteps.step, step.data)));
  // The crew's IMC plan stays in the Research step when the desk saves the team's notes there without it.
  // An angle save is a new version when the angle changed: the approval stays with the version it signed.
  const payload =
    step.data === "research" && before?.payload.imcPlan !== undefined && !("imcPlan" in parsed.data.payload)
      ? { ...parsed.data.payload, imcPlan: before.payload.imcPlan }
      : step.data === "angle"
        ? nextAnglePayload(before?.payload, parsed.data.payload)
        : parsed.data.payload;
  await saveStep(d, id, step.data, payload, score);
  const by = await displayName(d, guard.session.login);
  await recordSafely(deskStoreFor(d, guard.campaign, guard.session.token), (cur, desk) =>
    stepSavedEvents(cur, desk, step.data, before?.payload ?? null, payload, by),
  );
  return NextResponse.json({ ok: true, score });
}
