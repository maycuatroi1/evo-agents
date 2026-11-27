import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { guardSignedIn, refuseWithout } from "@/lib/access/guard";
import { bad } from "@/lib/access/http";
import { audit } from "@/lib/access/store";
import { GROUPS, groupLedger, isPeriod, ledgerCsv, totalsCsv, type LedgerGroup, type LedgerKind } from "@/lib/budgets/model";
import { ledgerRows } from "@/lib/budgets/store";

// The ledger of a period: every connector call that spent and every hub run, with their totals by connector, agent,
// campaign and person. `format=csv` exports exactly the rows shown (or one table with `group`), and the export is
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
  const rows = await ledgerRows(d, { period, at: new Date(), kind: (kind as LedgerKind | null) ?? undefined });
  if (p.get("format") !== "csv") {
    const totals = Object.fromEntries(GROUPS.map((g) => [g, groupLedger(rows, g)]));
    return NextResponse.json({ rows, totals }, { headers: { "Cache-Control": "no-store" } });
  }
  await audit(d, {
    actor: guard.actor,
    category: "budget",
    action: "ledger.export",
    target: group ? `${period} totals by ${group}` : `${rows.length} rows`,
    result: "ok",
    detail: { period, kind, group },
  });
  const csv = group ? totalsCsv(groupLedger(rows, group as LedgerGroup), group as LedgerGroup) : ledgerCsv(rows);
  const name = group ? `budget-${period}-by-${group}.csv` : `budget-ledger-${period}.csv`;
  return new NextResponse(csv, {
    headers: { "Content-Type": "text/csv; charset=utf-8", "Content-Disposition": `attachment; filename="${name}"`, "Cache-Control": "no-store" },
  });
}
