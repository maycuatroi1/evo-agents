import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { audit } from "@/lib/access/store";
import { guardImportAdmin } from "@/lib/drive/guard";
import { removeImport } from "@/lib/drive/store";

// Stop an import. What it copied stays in the Drive, read only; nothing is ever deleted in the source.
export async function DELETE(req: Request, ctx: { params: Promise<{ slug: string; id: string }> }) {
  const { slug, id } = await ctx.params;
  const guard = await guardImportAdmin(req, slug);
  if (!guard.ok) return guard.response;
  const d = db();
  if (!/^[0-9a-f-]{36}$/.test(id) || !(await removeImport(d, guard.space.id, id))) return NextResponse.json({ error: "no such import" }, { status: 404 });
  await audit(d, {
    actor: { login: guard.session.login, name: guard.session.name ?? guard.session.login },
    category: "connector",
    action: "drive.import.removed",
    target: guard.space.slug,
    result: "ok",
    detail: { importId: id },
  });
  return new NextResponse(null, { status: 204 });
}
