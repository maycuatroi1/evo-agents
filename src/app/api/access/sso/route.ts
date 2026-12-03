import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { guardWorkspaceAdmin } from "@/lib/access/guard";
import { bad, body, refused } from "@/lib/access/http";
import { BASE_PATH } from "@/lib/auth/instance";
import { orgBaseUrl, orgKeyMaterial } from "@/lib/auth/keys";
import { isConnectionId, listConnections, saveOidc, saveSaml, setConnectionEnabled, setSsoRequired, spUrls, ssoRequired } from "@/lib/auth/sso-connections";
import { config } from "@/lib/config";
import { currentOrg } from "@/lib/tenant/request";

// The organization's own SSO on the Access screen: its OIDC and SAML connections, what its IdP needs from it (the
// OIDC redirect URI, the SAML SP entity ID and ACS URL), and the "SSO required" rule. An admin alone reads or changes
// it; the OIDC client secret is written, never read back. Each change is in the audit log.
export async function GET(req: Request) {
  const guard = await guardWorkspaceAdmin(req);
  if (!guard.ok) return guard.response;
  const org = await currentOrg();
  const d = db();
  return NextResponse.json(
    { connections: await listConnections(d), sp: spUrls(`${orgBaseUrl(org, config())}${BASE_PATH}`), required: await ssoRequired(d) },
    { headers: { "Cache-Control": "no-store" } },
  );
}

const text = (v: unknown, max: number) => (typeof v === "string" && v.length <= max ? v : null);

/** One change at a time: { oidc: {issuer, clientId, clientSecret?} }, { saml: {idpMetadata} },
 * { enable: "oidc" | "saml", on }, or { required }. */
export async function PUT(req: Request) {
  const guard = await guardWorkspaceAdmin(req);
  if (!guard.ok) return guard.response;
  const b = await body(req);
  const d = db();
  try {
    if (b?.oidc && typeof b.oidc === "object") {
      const o = b.oidc as Record<string, unknown>;
      const issuer = text(o.issuer, 500);
      const clientId = text(o.clientId, 300);
      if (!issuer || !clientId) return bad("issuer and clientId are required");
      const org = await currentOrg();
      await saveOidc(d, orgKeyMaterial(org, config().sessionKey), guard.actor, { issuer, clientId, clientSecret: text(o.clientSecret, 1000) });
    } else if (b?.saml && typeof b.saml === "object") {
      const metadata = text((b.saml as Record<string, unknown>).idpMetadata, 100_000);
      if (!metadata) return bad("idpMetadata is required");
      await saveSaml(d, guard.actor, { idpMetadata: metadata });
    } else if (isConnectionId(b?.enable) && typeof b?.on === "boolean") {
      await setConnectionEnabled(d, guard.actor, b.enable, b.on);
    } else if (typeof b?.required === "boolean") {
      await setSsoRequired(d, guard.actor, b.required);
    } else {
      return bad("say what to change: oidc, saml, enable or required");
    }
  } catch (e) {
    return refused(e);
  }
  return NextResponse.json({ ok: true, connections: await listConnections(d), required: await ssoRequired(d) });
}
