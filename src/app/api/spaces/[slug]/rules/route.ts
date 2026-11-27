import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { refuseWithout } from "@/lib/access/guard";
import { brandRules } from "@/db/schema";
import { memberId } from "@/lib/create/store";
import { guardSpaceRow } from "@/lib/guard";
import { hubAs } from "@/lib/hub-as";
import { namesOf, translate } from "@/lib/rules/flow";
import { rulesOf, spaceAssets } from "@/lib/rules/store";
import { unusableAssets } from "@/lib/assets/store";

// A space's brand locks and rules. Anyone in the space reads them with what they blocked in the last 30 days; any
// member adds one in plain words, with assets of the space, and Brand Guardian translates it into checks.

const Body = z.object({
  text: z.string().trim().min(3).max(2000),
  assetIds: z.array(z.string().uuid()).max(8).default([]),
});

export async function GET(req: Request, ctx: { params: Promise<{ slug: string }> }) {
  const guard = await guardSpaceRow(req, (await ctx.params).slug, "viewer");
  if (!guard.ok) return guard.response;
  const rules = await rulesOf(db(), guard.space.id);
  const names = await namesOf(db(), rules.flatMap((r) => [r.createdBy, r.approvedBy]));
  const assets = await spaceAssets(db(), guard.space.id, [...new Set(rules.flatMap((r) => r.assetIds))]);
  return NextResponse.json({
    rules: rules.map((r) => ({ ...r, by: names[r.createdBy] ?? null, approver: r.approvedBy ? (names[r.approvedBy] ?? null) : null })),
    assets: assets.map((a) => ({ id: a.id, name: a.name })),
    role: guard.role,
    sandbox: !guard.space.hubProject,
  });
}

export async function POST(req: Request, ctx: { params: Promise<{ slug: string }> }) {
  const guard = await guardSpaceRow(req, (await ctx.params).slug, "member");
  if (!guard.ok) return guard.response;
  const refused = await refuseWithout(guard.session, "rule", `${guard.space.name}: add a rule`);
  if (refused) return refused;
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const d = db();
  const me = await memberId(d, guard.session.login);
  if (!me) return NextResponse.json({ error: "not a member of this workspace" }, { status: 403 });
  const { text, assetIds } = parsed.data;
  if ((await spaceAssets(d, guard.space.id, assetIds)).length !== new Set(assetIds).size) {
    return NextResponse.json({ error: "an attached asset is not in this space" }, { status: 400 });
  }
  // A brand lock keeps an asset in use: one whose usage rights ran out cannot be attached.
  const [expired] = await unusableAssets(d, guard.space.id, assetIds);
  if (expired) return NextResponse.json({ error: expired.reason, code: "rights_expired" }, { status: 422 });
  const [row] = await d
    .insert(brandRules)
    .values({ spaceId: guard.space.id, kind: "rule", subtype: "banned_content", title: text.split("\n")[0]!.slice(0, 120), text, assetIds: [...new Set(assetIds)], createdBy: me })
    .returning();
  const hub = guard.space.hubProject ? hubAs(guard.session.token) : null;
  const out = await translate(d, guard.space, row!, { login: guard.session.login, memberId: me, hub });
  return NextResponse.json(out, { status: 201 });
}
