import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { guardWorkspaceAdmin } from "@/lib/access/guard";
import { bad } from "@/lib/access/http";
import { AUDIT_CATEGORIES, auditCsv, type AuditCategory } from "@/lib/access/model";
import { audit, listAudit } from "@/lib/access/store";

function day(v: string | null, end: boolean): Date | undefined | null {
  if (!v) return undefined;
  if (!/^\d{4}-\d{2}-\d{2}$/.test(v)) return null;
  const d = new Date(`${v}T${end ? "23:59:59.999" : "00:00:00.000"}Z`);
  return Number.isNaN(d.getTime()) ? null : d;
}

// The Audit log tab, filtered by category, text and date range; `format=csv` exports exactly the rows shown, and the
// export itself is written to the log.
export async function GET(req: Request) {
  const guard = await guardWorkspaceAdmin(req);
  if (!guard.ok) return guard.response;
  const p = new URL(req.url).searchParams;
  const category = p.get("category");
  const from = day(p.get("from"), false);
  const to = day(p.get("to"), true);
  if ((category && !AUDIT_CATEGORIES.includes(category as AuditCategory)) || from === null || to === null) return bad("bad filter");
  const q = p.get("q")?.trim().slice(0, 100) || undefined;
  const d = db();
  const rows = await listAudit(d, { category: (category as AuditCategory) || undefined, q, from, to, limit: 1000 });
  if (p.get("format") !== "csv") return NextResponse.json({ rows }, { headers: { "Cache-Control": "no-store" } });
  await audit(d, { actor: guard.actor, category: "access", action: "audit.export", target: `${rows.length} rows`, result: "ok", detail: { category, q, from: p.get("from"), to: p.get("to") } });
  return new NextResponse(auditCsv(rows), {
    headers: { "Content-Type": "text/csv; charset=utf-8", "Content-Disposition": 'attachment; filename="audit-log.csv"', "Cache-Control": "no-store" },
  });
}
