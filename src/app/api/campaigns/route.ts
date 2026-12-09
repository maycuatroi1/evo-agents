import { desc, eq } from "drizzle-orm";
import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { campaigns, spaces } from "@/db/schema";
import { SOP_KEYS } from "@/lib/create/flow";
import { memberId } from "@/lib/create/store";
import { ensureCampaignFolder } from "@/lib/drive/store";
import { guardSpace } from "@/lib/guard";

const Body = z.object({ space: z.string().min(1), title: z.string().trim().min(1).max(200), sop: z.enum(SOP_KEYS) });

export async function GET(req: Request) {
  const space = new URL(req.url).searchParams.get("space") ?? "";
  const guard = await guardSpace(req, space, "viewer");
  if (!guard.ok) return guard.response;
  const rows = await db()
    .select({ id: campaigns.id, title: campaigns.title, sop: campaigns.sop, status: campaigns.status, createdAt: campaigns.createdAt })
    .from(campaigns)
    .innerJoin(spaces, eq(spaces.id, campaigns.spaceId))
    .where(eq(spaces.slug, space))
    .orderBy(desc(campaigns.createdAt))
    .limit(200);
  return NextResponse.json({ campaigns: rows });
}

export async function POST(req: Request) {
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const guard = await guardSpace(req, parsed.data.space, "member");
  if (!guard.ok) return guard.response;
  const d = db();
  const [sp] = await d.select({ id: spaces.id }).from(spaces).where(eq(spaces.slug, parsed.data.space));
  const me = await memberId(d, guard.session.login);
  if (!sp || !me) return NextResponse.json({ error: "unknown space" }, { status: 404 });
  const [row] = await d
    .insert(campaigns)
    .values({ spaceId: sp.id, title: parsed.data.title, sop: parsed.data.sop, createdBy: me })
    .returning({ id: campaigns.id });
  if (row) await ensureCampaignFolder(d, { spaceId: sp.id, campaignId: row.id, title: parsed.data.title, login: guard.session.login });
  return NextResponse.json({ id: row?.id }, { status: 201 });
}
