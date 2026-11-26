import { and, eq } from "drizzle-orm";
import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { isUniqueViolation } from "@/db/errors";
import { assets, deliverableVersions } from "@/db/schema";
import { FORMAT_KEYS, gateOf } from "@/lib/create/flow";
import { nextVersion } from "@/lib/create/proofing";
import { angleTotal, memberId, versionsOf } from "@/lib/create/store";
import { guardCampaign } from "@/lib/guard";
import { settleStatus } from "@/lib/review/store";
import { deskStoreFor } from "@/lib/thread/campaign";
import { displayName, recordSafely, versionEvents } from "@/lib/thread/record";

const Body = z
  .object({
    format: z.enum(FORMAT_KEYS),
    body: z.string().max(64_000).optional(),
    assetId: z.string().uuid().optional(),
    note: z.string().max(500).optional(),
    /** The send (`send-<n>`) or crew task (`task-<key>`) it came from: the version's provenance in the thread. */
    from: z
      .string()
      .regex(/^(send-\d{1,6}|task-[a-z0-9-]{1,60})$/)
      .optional(),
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
  if (parsed.data.assetId) {
    const [asset] = await d
      .select({ id: assets.id })
      .from(assets)
      .where(and(eq(assets.id, parsed.data.assetId), eq(assets.spaceId, guard.campaign.spaceId), eq(assets.status, "ready")));
    if (!asset) return NextResponse.json({ error: "no such asset in this space" }, { status: 404 });
  }
  const { from, ...fields } = parsed.data;
  // Two saves at once may pick the same number: the unique index refuses the second, which tries once more.
  for (let attempt = 0; ; attempt++) {
    const version = nextVersion(await versionsOf(d, guard.campaign.id));
    try {
      const [row] = await d
        .insert(deliverableVersions)
        .values({ campaignId: guard.campaign.id, version, createdBy: me, ...fields })
        .returning({ id: deliverableVersions.id, version: deliverableVersions.version });
      // A new live version opens a new round of the sign-off: an approved or returned campaign is in review again.
      const status = await settleStatus(d, guard.campaign);
      if (row) {
        const by = await displayName(d, guard.session.login);
        await recordSafely(deskStoreFor(d, guard.campaign, guard.session.token), (cur, desk) =>
          versionEvents(cur, desk, { id: row.id, version: row.version, format: fields.format, from: from ?? null, by }),
        );
      }
      return NextResponse.json({ ...row, status }, { status: 201 });
    } catch (e) {
      if (attempt > 0 || !isUniqueViolation(e)) throw e;
    }
  }
}
