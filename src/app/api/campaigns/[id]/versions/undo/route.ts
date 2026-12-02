import { eq } from "drizzle-orm";
import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { deliverableVersions } from "@/db/schema";
import { docRefOf } from "@/lib/create/direction";
import { FORMAT_KEYS } from "@/lib/create/flow";
import { undoTarget } from "@/lib/create/proofing";
import { versionsOf } from "@/lib/create/store";
import { guardCampaign } from "@/lib/guard";
import { settleStatus } from "@/lib/review/store";

// A deliverable's format, or one of the key message and design brief documents, which are versions too.
const Body = z.object({ format: z.union([z.enum(FORMAT_KEYS), z.string().refine((f) => docRefOf(f) !== null)]) });

// Undo marks the head version of a format reverted; nothing is deleted, so its pins and history stay readable.
export async function POST(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const guard = await guardCampaign(req, (await ctx.params).id, "member");
  if (!guard.ok) return guard.response;
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const d = db();
  const all = await versionsOf(d, guard.campaign.id);
  const target = undoTarget(all.filter((v) => v.format === parsed.data.format));
  if (!target) return NextResponse.json({ error: "nothing to undo" }, { status: 409 });
  await d.update(deliverableVersions).set({ reverted: true }).where(eq(deliverableVersions.id, target.id));
  const status = await settleStatus(d, guard.campaign);
  return NextResponse.json({ reverted: target.version, status });
}
