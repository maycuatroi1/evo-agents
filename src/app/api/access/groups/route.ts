import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { spaces } from "@/db/schema";
import { ROLE_RANK, type Role } from "@/db/access";
import { guardWorkspaceAdmin } from "@/lib/access/guard";
import { bad, body, refused, str } from "@/lib/access/http";
import { isWorkspaceRole } from "@/lib/access/model";
import { syncAfter } from "@/lib/access/run-sync";
import { addMapping, listMappings } from "@/lib/access/store";
import { listConnections } from "@/lib/auth/sso-connections";
import { config } from "@/lib/config";

// The Groups and SSO tab: which IdP group (the OIDC claim `groups`, or the SAML group attribute) gives which role.
export async function GET(req: Request) {
  const guard = await guardWorkspaceAdmin(req);
  if (!guard.ok) return guard.response;
  const cfg = config();
  const on = (await listConnections(db())).filter((c) => c.enabled && c.issuer);
  return NextResponse.json(
    {
      mappings: await listMappings(db()),
      spaces: await db().select({ slug: spaces.slug, name: spaces.name }).from(spaces).orderBy(spaces.name),
      // The organization's own connections that are on (the groups come from them), or the dev stand-in.
      issuer: on.length ? on.map((c) => `${c.id.toUpperCase()} ${c.issuer}`).join(", ") : null,
      dev: cfg.sso === "dev",
    },
    { headers: { "Cache-Control": "no-store" } },
  );
}

export async function POST(req: Request) {
  const guard = await guardWorkspaceAdmin(req);
  if (!guard.ok) return guard.response;
  const b = await body(req);
  const claim = str(b?.claim);
  const space = b?.space == null || b.space === "" ? null : str(b.space, 100);
  const spaceRole = typeof b?.spaceRole === "string" && b.spaceRole in ROLE_RANK ? (b.spaceRole as Role) : null;
  if (!claim || !isWorkspaceRole(b?.workspaceRole) || (space && !spaceRole)) return bad("claim, workspaceRole and, with a space, spaceRole are required");
  try {
    await addMapping(db(), guard.actor, { claim, workspaceRole: b.workspaceRole, space, spaceRole });
  } catch (e) {
    if ((e as { code?: string }).code === "23505") return bad("this group is already mapped for that space", 409);
    return refused(e);
  }
  return NextResponse.json({ mappings: await listMappings(db()), sync: await syncAfter(db(), guard.actor) }, { status: 201 });
}
