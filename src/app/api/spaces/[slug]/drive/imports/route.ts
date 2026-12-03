import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { audit } from "@/lib/access/store";
import { currentVault } from "@/lib/connectors/vault";
import { guardImportAdmin } from "@/lib/drive/guard";
import { cleanName, parseCredential, parseScope, PROVIDERS } from "@/lib/drive/model";
import { createImport } from "@/lib/drive/store";

const Body = z.object({
  provider: z.enum(PROVIDERS),
  name: z.string().max(120),
  scope: z.unknown(),
  credential: z.unknown(),
  everyHours: z.number().int().min(1).max(24 * 7).default(24),
});

// A read-only import of a company drive into the space's Drive: SharePoint, Google Drive or S3. An admin whose profile
// allows connectors sets it up; the credential is sealed at once and never comes back to a browser or a log.
export async function POST(req: Request, ctx: { params: Promise<{ slug: string }> }) {
  const guard = await guardImportAdmin(req, (await ctx.params).slug);
  if (!guard.ok) return guard.response;
  const parsed = Body.safeParse(await req.json().catch(() => null));
  const name = parsed.success ? cleanName(parsed.data.name) : null;
  if (!parsed.success || !name) return NextResponse.json({ error: "an import needs a source and a name" }, { status: 400 });
  const scope = parseScope(parsed.data.provider, parsed.data.scope);
  if (!scope.ok) return NextResponse.json({ error: scope.error }, { status: 400 });
  const credential = parseCredential(parsed.data.provider, parsed.data.credential);
  if (!credential.ok) return NextResponse.json({ error: credential.error }, { status: 400 });
  const d = db();
  const out = await createImport(d, (await currentVault()), {
    spaceId: guard.space.id,
    provider: parsed.data.provider,
    name,
    scope: scope.scope,
    credential: credential.fields,
    everyHours: parsed.data.everyHours,
    login: guard.session.login,
  });
  if ("error" in out) return NextResponse.json({ error: out.error }, { status: out.status });
  await audit(d, {
    actor: { login: guard.session.login, name: guard.session.name ?? guard.session.login },
    category: "connector",
    action: "drive.import.created",
    target: `${guard.space.slug}: ${name}`,
    result: "ok",
    detail: { provider: parsed.data.provider, importId: out.id },
  });
  return NextResponse.json(out, { status: 201 });
}
