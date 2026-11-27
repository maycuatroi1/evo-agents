import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { guardSignedIn } from "@/lib/access/guard";
import { bad, body, str } from "@/lib/access/http";
import { isLevel, isPeriod } from "@/lib/budgets/model";
import { BudgetError, requestOverrun } from "@/lib/budgets/store";

// Ask for more on a budget in its current period: anyone signed in may ask (a spend held at the limit files one by
// itself); who holds the budget permission answers it.
export async function POST(req: Request) {
  const guard = await guardSignedIn(req);
  if (!guard.ok) return guard.response;
  const b = await body(req);
  const subject = b?.level === "workspace" ? "" : str(b?.subject, 100);
  const reason = str(b?.reason, 500);
  const amountUsd = b?.amountUsd;
  if (!b || !isLevel(b.level) || !isPeriod(b.period) || subject === null || !reason) return bad("name the budget and say why");
  if (typeof amountUsd !== "number" || !Number.isFinite(amountUsd) || amountUsd <= 0 || amountUsd > 1_000_000) return bad("the amount is in USD");
  const campaignId = typeof b.campaignId === "string" && /^[0-9a-f-]{36}$/i.test(b.campaignId) ? b.campaignId : null;
  try {
    const id = await requestOverrun(db(), guard.actor, { level: b.level, subject, period: b.period, amountUsd: Math.ceil(amountUsd), reason, campaignId });
    return NextResponse.json({ id }, { status: 201 });
  } catch (e) {
    if (e instanceof BudgetError) return bad(e.message, e.status);
    throw e;
  }
}
