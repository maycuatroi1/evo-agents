import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { currentVault } from "@/lib/connectors/vault";
import { memberId } from "@/lib/create/store";
import { bucket } from "@/lib/dam/bucket";
import { guardImportRun } from "@/lib/drive/guard";
import { runImport } from "@/lib/drive/store";
import { hubAs } from "@/lib/hub-as";
import { graphSpace, syncImportedGraph } from "@/lib/kg/store";

// "Sync now": one pass of the import, then the copied files go into the project graph under the space's audience,
// written with the person's own session.
export const maxDuration = 300;

export async function POST(req: Request, ctx: { params: Promise<{ slug: string; id: string }> }) {
  const { slug, id } = await ctx.params;
  const guard = await guardImportRun(req, slug);
  if (!guard.ok) return guard.response;
  if (!/^[0-9a-f-]{36}$/.test(id)) return NextResponse.json({ error: "no such import" }, { status: 404 });
  const d = db();
  const me = await memberId(d, guard.session.login);
  if (!me) return NextResponse.json({ error: "not a member of this workspace" }, { status: 403 });
  const run = await runImport(d, { bucket, vault: (await currentVault()) }, guard.space.id, id, me);
  if ("error" in run && !("added" in run)) return NextResponse.json({ error: run.error }, { status: run.status });
  let graph: { status: string; documents: number; skipped?: string } | null = null;
  const space = await graphSpace(d, slug);
  if (space && run.added + run.updated > 0) {
    const out = await syncImportedGraph(d, hubAs(guard.session.token), space).catch(() => null);
    graph = out ? { status: out.status, documents: out.documents, ...(out.skipped ? { skipped: out.skipped } : {}) } : { status: "unavailable", documents: 0 };
  }
  return NextResponse.json({ ...run, graph });
}
