import { db } from "@/db/client";
import { catalogCsv, filterCatalog, type RightsFilter } from "@/lib/assets/rights";
import { catalogOf } from "@/lib/assets/store";
import { guardSpaceRow } from "@/lib/guard";

const FILTERS: RightsFilter[] = ["all", "ok", "soon", "expired", "none"];

// The catalog as CSV, with the board's filter: what legal reads to check the rights of a space.
export async function GET(req: Request, ctx: { params: Promise<{ slug: string }> }) {
  const slug = (await ctx.params).slug;
  const guard = await guardSpaceRow(req, slug, "viewer");
  if (!guard.ok) return guard.response;
  const q = new URL(req.url).searchParams;
  const rights = FILTERS.find((f) => f === q.get("rights")) ?? "all";
  const { assets } = await catalogOf(db(), guard.space.id);
  const rows = filterCatalog(assets, { q: q.get("q") ?? "", rights, collection: q.get("collection"), tag: q.get("tag"), needs: q.get("needs") === "1" });
  return new Response(catalogCsv(rows), {
    headers: {
      "Content-Type": "text/csv; charset=utf-8",
      "Content-Disposition": `attachment; filename="assets-${guard.space.slug}.csv"`,
      "Cache-Control": "no-store",
    },
  });
}
