import { NextResponse } from "next/server";
import { ApprovalError, approveOrg, DEFAULT_BUDGET_USD } from "@/lib/platform/approve";
import { approveDeps } from "@/lib/platform/deps";
import { guardPlatform } from "@/lib/platform/http";
import { HubError } from "@/lib/hub";

// Approve an organization (platform admins only): its hub app, project, DLP policy, webhook, grants, worker and
// Budgets cap, then its AI on. Running it again after a failure finishes the rest.
export async function POST(req: Request, ctx: { params: Promise<{ slug: string }> }) {
  const guard = await guardPlatform(req, { write: true });
  if (!guard.ok) return guard.response;
  const b = (await req.json().catch(() => null)) as { budgetUsd?: unknown } | null;
  const budgetUsd = b?.budgetUsd === undefined ? DEFAULT_BUDGET_USD : Number(b.budgetUsd);
  const { slug } = await ctx.params;
  try {
    const out = await approveOrg(await approveDeps(), slug, { budgetUsd });
    return NextResponse.json({ slug, status: "active", ...out });
  } catch (e) {
    if (e instanceof ApprovalError) return NextResponse.json({ error: e.message }, { status: e.status });
    if (e instanceof HubError) return NextResponse.json({ error: `${e.message} (approve again to finish)` }, { status: 502 });
    throw e;
  }
}
