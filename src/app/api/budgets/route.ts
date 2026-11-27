import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { guardSignedIn, refuseWithout } from "@/lib/access/guard";
import { bad, body, str } from "@/lib/access/http";
import { cleanThresholds, isLevel, isPeriod, periodEnd, periodStart, type BudgetLevel, type Period } from "@/lib/budgets/model";
import { BudgetError, budgetViews, deleteBudget, recentAlerts, saveBudget, settleHubRuns, subjects } from "@/lib/budgets/store";
import { hubAs } from "@/lib/hub-as";

// The Budgets screen: every budget of a period with what it counted, its overrun requests and the recent alerts
// (GET); set one (PUT) or remove one (DELETE). Each needs the budget permission of the person's profile.

const MAX_USD = 10_000_000;

function failed(e: unknown): NextResponse {
  if (e instanceof BudgetError) return bad(e.message, e.status);
  throw e;
}

export async function GET(req: Request) {
  const guard = await guardSignedIn(req);
  if (!guard.ok) return guard.response;
  const refused = await refuseWithout(guard.session, "budget", "budgets: read");
  if (refused) return refused;
  const p = new URL(req.url).searchParams.get("period") ?? "month";
  if (!isPeriod(p)) return bad("bad period");
  const d = db();
  const now = new Date();
  // The composer's open hub runs, read again as the viewer, so their spend is current here.
  await settleHubRuns(d, hubAs(guard.session.token)).catch(() => undefined);
  const [budgets, alerts, subjectList] = await Promise.all([budgetViews(d, p, now), recentAlerts(d), subjects(d)]);
  return NextResponse.json(
    { period: p, from: periodStart(p, now).toISOString(), to: periodEnd(p, now).toISOString(), budgets, alerts, subjects: subjectList },
    { headers: { "Cache-Control": "no-store" } },
  );
}

function key(b: Record<string, unknown>): { level: BudgetLevel; subject: string; period: Period } | null {
  const subject = b.level === "workspace" ? "" : str(b.subject, 100);
  if (!isLevel(b.level) || !isPeriod(b.period) || subject === null) return null;
  return { level: b.level, subject, period: b.period };
}

export async function PUT(req: Request) {
  const guard = await guardSignedIn(req);
  if (!guard.ok) return guard.response;
  const refused = await refuseWithout(guard.session, "budget", "budgets: set");
  if (refused) return refused;
  const b = await body(req);
  const k = b && key(b);
  if (!b || !k) return bad("name the budget's level, subject and period");
  const limitUsd = b.limitUsd;
  if (typeof limitUsd !== "number" || !Number.isFinite(limitUsd) || limitUsd < 0 || limitUsd > MAX_USD) return bad("the limit is an amount in USD");
  const thresholds = cleanThresholds(b.thresholds ?? [50, 80, 100]);
  if (!thresholds) return bad("thresholds are whole percents from 1 to 100, at most 6");
  if (b.atLimit !== "block" && b.atLimit !== "ask") return bad("at the limit: block or ask");
  try {
    await saveBudget(db(), guard.actor, { ...k, limitUsd: Math.round(limitUsd * 100) / 100, thresholds, atLimit: b.atLimit });
  } catch (e) {
    return failed(e);
  }
  return NextResponse.json({ ok: true });
}

export async function DELETE(req: Request) {
  const guard = await guardSignedIn(req);
  if (!guard.ok) return guard.response;
  const refused = await refuseWithout(guard.session, "budget", "budgets: delete");
  if (refused) return refused;
  const b = await body(req);
  const k = b && key(b);
  if (!k) return bad("name the budget's level, subject and period");
  await deleteBudget(db(), guard.actor, k);
  return NextResponse.json({ ok: true });
}
