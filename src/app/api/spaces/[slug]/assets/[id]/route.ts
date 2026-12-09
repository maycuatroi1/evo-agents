import { NextResponse } from "next/server";
import { z } from "zod";
import { atLeast } from "@/db/access";
import { db } from "@/db/client";
import { cleanTag, parseConsent, parseRights } from "@/lib/assets/rights";
import { applyBulk, assetDetail, setConsent } from "@/lib/assets/store";
import { guardSpaceRow } from "@/lib/guard";

type Ctx = { params: Promise<{ slug: string; id: string }> };

// One asset: its rights, provenance, approver and usage per campaign. A member changes its tags; a team lead and
// above set its usage rights, which the audit log keeps.
export async function GET(req: Request, ctx: Ctx) {
  const { slug, id } = await ctx.params;
  const guard = await guardSpaceRow(req, slug, "viewer");
  if (!guard.ok) return guard.response;
  const detail = await assetDetail(db(), guard.space.id, id);
  if (!detail) return NextResponse.json({ error: "no such asset" }, { status: 404 });
  return NextResponse.json({ ...detail, role: guard.role }, { headers: { "Cache-Control": "no-store" } });
}

const Body = z.object({ rights: z.unknown().optional(), consent: z.unknown().optional(), tags: z.array(z.string().max(60)).max(30).optional() });

export async function PATCH(req: Request, ctx: Ctx) {
  const { slug, id } = await ctx.params;
  const guard = await guardSpaceRow(req, slug, "member");
  if (!guard.ok) return guard.response;
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success || (parsed.data.rights === undefined && parsed.data.tags === undefined && parsed.data.consent === undefined)) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const d = db();
  const detail = await assetDetail(d, guard.space.id, id);
  if (!detail) return NextResponse.json({ error: "no such asset" }, { status: 404 });
  const actor = { login: guard.session.login, name: guard.session.name ?? guard.session.login };
  if (parsed.data.rights !== undefined) {
    if (!atLeast(guard.role, "team_lead")) return NextResponse.json({ error: "a team lead or above sets usage rights" }, { status: 403 });
    const rights = parseRights(parsed.data.rights);
    if (!rights.ok) return NextResponse.json({ error: rights.error }, { status: 400 });
    await applyBulk(d, guard.space.id, [id], { kind: "rights", rights: rights.rights }, actor);
  }
  if (parsed.data.consent !== undefined) {
    if (!atLeast(guard.role, "team_lead")) return NextResponse.json({ error: "a team lead or above records a model release" }, { status: 403 });
    const consent = parseConsent(parsed.data.consent);
    if (!consent.ok) return NextResponse.json({ error: consent.error }, { status: 400 });
    await setConsent(d, guard.space.id, id, consent.consent, actor);
  }
  if (parsed.data.tags !== undefined) {
    const want = [...new Set(parsed.data.tags.map(cleanTag).filter((t): t is string => !!t))];
    for (const tag of detail.asset.tags.filter((t) => !want.includes(t))) await applyBulk(d, guard.space.id, [id], { kind: "untag", tag }, actor);
    for (const tag of want.filter((t) => !detail.asset.tags.includes(t))) await applyBulk(d, guard.space.id, [id], { kind: "tag", tag }, actor);
  }
  return NextResponse.json({ ...(await assetDetail(d, guard.space.id, id)), role: guard.role });
}
