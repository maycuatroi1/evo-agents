import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { guardSignedIn, refuseWithout } from "@/lib/access/guard";
import { bad } from "@/lib/access/http";
import { audit } from "@/lib/access/store";
import { GROUPS, isPeriod, ledgerCsv, totalsCsv, type LedgerGroup, type LedgerKind } from "@/lib/budgets/model";
import { LEDGER_SHOWN, ledgerRows, ledgerTotals, settleHubRuns } from "@/lib/budgets/store";
import { hubAs } from "@/lib/hub-as";

// The ledger of a period: every connector call that spent and every hub run, with their totals by connector, agent,
// campaign and person. The screen gets the newest LEDGER_SHOWN rows; the totals are summed in the database over the
// whole period. `format=csv` exports every row of the period (or one table of totals with `group`), and the export is
// written to the audit log.
export async function GET(req: Request) {
  const guard = await guardSignedIn(req);
  if (!guard.ok) return guard.response;
  const refused = await refuseWithout(guard.session, "budget", "budgets: ledger");
  if (refused) return refused;
  const p = new URL(req.url).searchParams;
  const period = p.get("period") ?? "month";
  const kind = p.get("kind") || null;
  const group = p.get("group") || null;
  if (!isPeriod(period) || (kind !== null && kind !== "call" && kind !== "run") || (group !== null && !(GROUPS as readonly string[]).includes(group))) {
    return bad("bad filter");
  }
  const d = db();
  // The composer's open hub runs, read again as the viewer, so their spend is current here.
  await settleHubRuns(d, hubAs(guard.session.token)).catch(() => undefined);
  const f = { period, at: new Date(), kind: (kind as LedgerKind | null) ?? undefined };
  if (p.get("format") !== "csv") {
    const [rows, ...byGroup] = await Promise.all([ledgerRows(d, { ...f, limit: LEDGER_SHOWN }), ...GROUPS.map((g) => ledgerTotals(d, f, g))]);
    const totals = Object.fromEntries(GROUPS.map((g, i) => [g, byGroup[i]]));
    return NextResponse.json({ rows, totals }, { headers: { "Cache-Control": "no-store" } });
  }
  const rows = group ? [] : await ledgerRows(d, { ...f, limit: null });
  await audit(d, {
    actor: guard.actor,
    category: "budget",
    action: "ledger.export",
    target: group ? `${period} totals by ${group}` : `${rows.length} rows`,
    result: "ok",
    detail: { period, kind, group },
  });
  const csv = group ? totalsCsv(await ledgerTotals(d, f, group as LedgerGroup), group as LedgerGroup) : ledgerCsv(rows);
  const name = group ? `budget-${period}-by-${group}.csv` : `budget-ledger-${period}.csv`;
  return new NextResponse(csv, {
    headers: { "Content-Type": "text/csv; charset=utf-8", "Content-Disposition": `attachment; filename="${name}"`, "Cache-Control": "no-store" },
  });
}
