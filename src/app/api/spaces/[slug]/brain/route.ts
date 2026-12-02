import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { BrainInput, brainHash } from "@/lib/brain/document";
import { BrainChanged, loadBrain } from "@/lib/brain/store";
import { memberIdOf } from "@/lib/connectors/http-api";
import { brainDraftOf, saveBrainDraft } from "@/lib/knowledge/store";
import { parseWindow } from "@/lib/knowledge/lifecycle";
import { guardSpaceRow } from "@/lib/guard";

type Ctx = { params: Promise<{ slug: string }> };

/** A save names the brain it was made from, the `hash` the GET gave. */
const SaveInput = BrainInput.extend({
  base: z.string().regex(/^[0-9a-f]{64}$/, "base: the hash of the brain you edited"),
  validFrom: z.string().optional().nullable(),
  validUntil: z.string().optional().nullable(),
});

/** The space's approved brain (five layers, banned terms and leadership standards), the draft waiting for review, and
 * where its sync with the hub stands. */
export async function GET(req: Request, ctx: Ctx) {
  const guard = await guardSpaceRow(req, (await ctx.params).slug, "viewer");
  if (!guard.ok) return guard.response;
  const { space } = guard;
  const brain = await loadBrain(db(), space);
  return NextResponse.json({
    brain,
    hash: brainHash(brain),
    draft: await brainDraftOf(db(), space.id),
    role: guard.role,
    sync: {
      hubProject: space.hubProject,
      syncedAt: space.brainSyncedAt,
      hubVersion: space.brainSyncedVersion,
      changedHere: brainHash(brain) !== space.brainSyncedHash,
    },
  });
}

// An edit of the brain is a draft: a team lead and above write it, the Creative Director approves it (the review
// route), and until then the agents and the hub sync keep the approved brain.
export async function PUT(req: Request, ctx: Ctx) {
  const guard = await guardSpaceRow(req, (await ctx.params).slug, "team_lead");
  if (!guard.ok) return guard.response;
  const parsed = SaveInput.safeParse(await req.json().catch(() => null));
  if (!parsed.success) {
    return NextResponse.json({ error: parsed.error.issues[0]?.message ?? "bad request" }, { status: 400 });
  }
  const { base, validFrom, validUntil, ...edited } = parsed.data;
  const window = parseWindow({ validFrom, validUntil });
  if (!window.ok) return NextResponse.json({ error: window.error }, { status: 400 });
  const d = db();
  try {
    await saveBrainDraft(d, guard.space, { name: guard.space.name, ...edited }, base, {
      memberId: await memberIdOf(d, guard.session.login),
      validFrom: window.validFrom,
      validUntil: window.validUntil,
    });
  } catch (e) {
    if (!(e instanceof BrainChanged)) throw e;
    return NextResponse.json({ error: "the brain changed since you opened it: reload, then edit again" }, { status: 409 });
  }
  return NextResponse.json({ ok: true, status: "draft" });
}
