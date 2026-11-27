import { NextResponse } from "next/server";
import { and, eq } from "drizzle-orm";
import { z } from "zod";
import type { Role } from "@/db/access";
import { db } from "@/db/client";
import { refuseWithout } from "@/lib/access/guard";
import { brandRules, spaces } from "@/db/schema";
import { memberId } from "@/lib/create/store";
import { guardSpaceRow } from "@/lib/guard";
import { hubAs } from "@/lib/hub-as";
import { refresh, translate } from "@/lib/rules/flow";
import { nextStatus, RULE_ACTIONS, ruleRefusal, type RuleAction } from "@/lib/rules/model";
import { spaceAssets } from "@/lib/rules/store";
import { unusableAssets } from "@/lib/assets/store";

// One brand lock or rule. A view reads a hub translation again until Brand Guardian answered. Its author sends the
// draft for approval; a Creative Director approves it, and only then it binds every flow, sends it back or retires it.

const Body = z.object({
  action: z.enum(RULE_ACTIONS),
  text: z.string().trim().min(3).max(2000).optional(),
  assetIds: z.array(z.string().uuid()).max(8).optional(),
});

const NEEDED: Record<RuleAction, Role> = { send: "member", edit: "member", approve: "creative_director", reject: "creative_director", retire: "creative_director" };

async function load(id: string) {
  if (!/^[0-9a-f-]{36}$/.test(id)) return null;
  const [found] = await db().select({ rule: brandRules, slug: spaces.slug }).from(brandRules).innerJoin(spaces, eq(spaces.id, brandRules.spaceId)).where(eq(brandRules.id, id));
  return found ?? null;
}

export async function GET(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const found = await load((await ctx.params).id);
  if (!found) return NextResponse.json({ error: "no such rule" }, { status: 404 });
  const guard = await guardSpaceRow(req, found.slug, "viewer");
  if (!guard.ok) return guard.response;
  const me = await memberId(db(), guard.session.login);
  if (!me) return NextResponse.json(found.rule);
  const hub = guard.space.hubProject ? hubAs(guard.session.token) : null;
  return NextResponse.json(await refresh(db(), guard.space, found.rule, { login: guard.session.login, memberId: me, hub }));
}

export async function POST(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const found = await load((await ctx.params).id);
  if (!found) return NextResponse.json({ error: "no such rule" }, { status: 404 });
  const { action } = parsed.data;
  const guard = await guardSpaceRow(req, found.slug, NEEDED[action]);
  if (!guard.ok) return guard.response;
  const { rule } = found;
  // The permission profile's rule switch covers writing a rule, not the Creative Director's review of it.
  if (action !== "approve" && action !== "reject") {
    const refused = await refuseWithout(guard.session, "rule", `${guard.space.name}: ${action} ${rule.title}`);
    if (refused) return refused;
  }
  const why = ruleRefusal(rule, action, guard.role);
  if (why) return NextResponse.json({ error: why }, { status: guard.role === "viewer" ? 403 : 409 });
  const d = db();
  const me = await memberId(d, guard.session.login);
  if (!me) return NextResponse.json({ error: "not a member of this workspace" }, { status: 403 });
  const still = and(eq(brandRules.id, rule.id), eq(brandRules.status, rule.status));
  const moved = () => NextResponse.json({ error: "the rule moved: reload" }, { status: 409 });

  if (action === "edit") {
    const assetIds = [...new Set(parsed.data.assetIds ?? rule.assetIds)];
    if ((await spaceAssets(d, guard.space.id, assetIds)).length !== assetIds.length) {
      return NextResponse.json({ error: "an attached asset is not in this space" }, { status: 400 });
    }
    const [expired] = await unusableAssets(d, guard.space.id, assetIds.filter((a) => !rule.assetIds.includes(a)));
    if (expired) return NextResponse.json({ error: expired.reason, code: "rights_expired" }, { status: 422 });
    const text = parsed.data.text ?? rule.text;
    const [row] = await d
      .update(brandRules)
      .set({ text, title: text.split("\n")[0]!.slice(0, 120), assetIds, status: "translating", dryRun: null, translation: null, approvedBy: null, approvedAt: null, updatedAt: new Date() })
      .where(still)
      .returning();
    if (!row) return moved();
    const hub = guard.space.hubProject ? hubAs(guard.session.token) : null;
    return NextResponse.json(await translate(d, guard.space, row, { login: guard.session.login, memberId: me, hub }));
  }

  const decided = action === "approve" ? { approvedBy: me, approvedAt: new Date() } : {};
  const [row] = await d.update(brandRules).set({ status: nextStatus(action), ...decided, updatedAt: new Date() }).where(still).returning();
  return row ? NextResponse.json(row) : moved();
}
