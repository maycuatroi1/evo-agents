import { NextResponse } from "next/server";
import { ApprovalError, suspendOrg } from "@/lib/platform/approve";
import { suspendDeps } from "@/lib/platform/deps";
import { guardPlatform } from "@/lib/platform/http";
import { HubError } from "@/lib/hub";

// Suspend an organization (platform admins only): its subdomain refuses everyone, sign-in included, and its hub app
// is revoked.
export async function POST(req: Request, ctx: { params: Promise<{ slug: string }> }) {
  const guard = await guardPlatform(req, { write: true });
  if (!guard.ok) return guard.response;
  const { slug } = await ctx.params;
  try {
    await suspendOrg(await suspendDeps(), slug);
    return NextResponse.json({ slug, status: "suspended" });
  } catch (e) {
    if (e instanceof ApprovalError) return NextResponse.json({ error: e.message }, { status: e.status });
    if (e instanceof HubError) return NextResponse.json({ error: `${e.message} (suspend again to revoke the hub app)` }, { status: 502 });
    throw e;
  }
}
