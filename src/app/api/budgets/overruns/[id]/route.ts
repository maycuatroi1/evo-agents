import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { guardSignedIn, refuseWithout } from "@/lib/access/guard";
import { bad, body } from "@/lib/access/http";
import { BudgetError, decideOverrun } from "@/lib/budgets/store";

// Approve or decline an overrun request: an approval raises its budget's limit by the amount until the period ends.
export async function POST(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const guard = await guardSignedIn(req);
  if (!guard.ok) return guard.response;
  const { id } = await ctx.params;
  const refused = await refuseWithout(guard.session, "budget", `overrun request ${id.slice(0, 36)}`);
  if (refused) return refused;
  if (!/^[0-9a-f-]{36}$/i.test(id)) return bad("no such request", 404);
  const b = await body(req);
  if (!b || typeof b.approve !== "boolean") return bad("approve or decline");
  const amount = b.amountUsd;
  if (amount !== undefined && (typeof amount !== "number" || !Number.isFinite(amount) || amount <= 0 || amount > 1_000_000)) return bad("the amount is in USD");
  try {
    const request = await decideOverrun(db(), guard.actor, id, b.approve, amount === undefined ? undefined : Math.ceil(amount));
    return NextResponse.json({ request });
  } catch (e) {
    if (e instanceof BudgetError) return bad(e.message, e.status);
    throw e;
  }
}
