import { eq } from "drizzle-orm";
import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { driveImports } from "@/db/schema";
import { audit } from "@/lib/access/store";
import { currentVault } from "@/lib/connectors/vault";
import { guardImportAdmin } from "@/lib/drive/guard";
import { parseCredential } from "@/lib/drive/model";
import { resealImport } from "@/lib/drive/store";

// Sign an import in again: a new read-only credential replaces the one its source refused.
export async function PUT(req: Request, ctx: { params: Promise<{ slug: string; id: string }> }) {
  const { slug, id } = await ctx.params;
  const guard = await guardImportAdmin(req, slug);
  if (!guard.ok) return guard.response;
  if (!/^[0-9a-f-]{36}$/.test(id)) return NextResponse.json({ error: "no such import" }, { status: 404 });
  const d = db();
  const [imp] = await d.select({ provider: driveImports.provider, spaceId: driveImports.spaceId }).from(driveImports).where(eq(driveImports.id, id));
  if (!imp || imp.spaceId !== guard.space.id) return NextResponse.json({ error: "no such import" }, { status: 404 });
  const credential = parseCredential(imp.provider, ((await req.json().catch(() => null)) as { credential?: unknown } | null)?.credential);
  if (!credential.ok) return NextResponse.json({ error: credential.error }, { status: 400 });
  if (!(await resealImport(d, (await currentVault()), guard.space.id, id, credential.fields))) {
    return NextResponse.json({ error: "this organization has no key yet: no credential can be stored" }, { status: 503 });
  }
  await audit(d, {
    actor: { login: guard.session.login, name: guard.session.name ?? guard.session.login },
    category: "connector",
    action: "drive.import.signed_in",
    target: guard.space.slug,
    result: "ok",
    detail: { importId: id, provider: imp.provider },
  });
  return NextResponse.json({ ok: true });
}
