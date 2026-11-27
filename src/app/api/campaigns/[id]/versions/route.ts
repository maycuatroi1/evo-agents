import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { FORMAT_KEYS } from "@/lib/create/flow";
import { createVersion } from "@/lib/create/versions";
import { guardCampaign } from "@/lib/guard";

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
  const { from, ...fields } = parsed.data;
  const made = await createVersion(db(), guard.campaign, guard.session, fields, from ?? null);
  if (!made.ok) return NextResponse.json({ error: made.error, ...(made.code ? { code: made.code } : {}) }, { status: made.status });
  return NextResponse.json({ ...made.row, status: made.status }, { status: 201 });
}
