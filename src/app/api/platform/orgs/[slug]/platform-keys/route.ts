import { NextResponse } from "next/server";
import { z } from "zod";
import { controlDb } from "@/db/control/client";
import { setOrgPlatformKeys } from "@/lib/platform/provider-keys";
import { guardPlatform } from "@/lib/platform/http";
import { directory } from "@/lib/tenant/directory";

const Body = z.object({ on: z.boolean().optional(), capUsd: z.number().finite().min(0).max(1_000_000).optional() });

// Turn the platform's keys on or off for an organization, or set what its calls with them may spend in a month
// (platform admins only).
export async function PATCH(req: Request, ctx: { params: Promise<{ slug: string }> }) {
  const guard = await guardPlatform(req, { write: true });
  if (!guard.ok) return guard.response;
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const { slug } = await ctx.params;
  const set = await setOrgPlatformKeys(controlDb(), slug, parsed.data);
  if (!set) return NextResponse.json({ error: "no such organization" }, { status: 404 });
  (await directory()).forget(slug);
  return NextResponse.json({ slug, platformKeys: set });
}
