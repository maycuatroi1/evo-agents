import { inArray } from "drizzle-orm";
import { NextResponse } from "next/server";
import type { Db } from "@/db/client";
import { members } from "@/db/schema";
import { assigneesOf, mergePatch, ReviewConfigPatchSchema, type ReviewConfigPatch } from "./config";

// The change of a space's or a campaign's review configuration, as both routes take it: the body checked, merged into
// the stored patch, and every person a level names a member of the workspace.

export async function patchFromBody(db: Db, req: Request, stored: unknown): Promise<{ ok: true; patch: ReviewConfigPatch | null } | { ok: false; response: NextResponse }> {
  const parsed = ReviewConfigPatchSchema.safeParse(await req.json().catch(() => null));
  if (!parsed.success) {
    const why = parsed.error.issues[0]?.message ?? "bad request";
    return { ok: false, response: NextResponse.json({ error: why }, { status: 400 }) };
  }
  if (parsed.data.chain === undefined && parsed.data.gates === undefined) {
    return { ok: false, response: NextResponse.json({ error: "nothing to change" }, { status: 400 }) };
  }
  const patch = mergePatch(stored, parsed.data);
  const named = [...new Set(assigneesOf(patch))];
  if (named.length) {
    const found = await db.select({ id: members.id }).from(members).where(inArray(members.id, named));
    if (found.length !== named.length) return { ok: false, response: NextResponse.json({ error: "a level names someone who is not a member" }, { status: 400 }) };
  }
  return { ok: true, patch };
}
