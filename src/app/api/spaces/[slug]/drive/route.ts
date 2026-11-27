import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { driveTree, listImports } from "@/lib/drive/store";
import { guardSpaceRow } from "@/lib/guard";

// The Drive of a space: its folders, of the space and of its campaigns, the imports that fill read-only folders, and
// the bytes the space holds. Anyone in the space reads it.
export async function GET(req: Request, ctx: { params: Promise<{ slug: string }> }) {
  const guard = await guardSpaceRow(req, (await ctx.params).slug, "viewer");
  if (!guard.ok) return guard.response;
  const d = db();
  const [tree, imports] = await Promise.all([driveTree(d, guard.space.id), listImports(d, guard.space.id)]);
  return NextResponse.json({ ...tree, imports, role: guard.role }, { headers: { "Cache-Control": "no-store" } });
}
