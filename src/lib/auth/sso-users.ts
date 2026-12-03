import { randomBytes } from "node:crypto";
import { and, eq, isNull, sql } from "drizzle-orm";
import type { SSOUserResolution, SSOUserResolutionInput } from "@better-auth/sso";
import type { Db } from "@/db/client";
import { authUsers, invites, members } from "@/db/schema";
import { groupsOf } from "../access/model";
import { signIn } from "../access/store";
import { toIdentity } from "../sso";
import type { Org } from "../tenant/context";
import { memberForSso, normalEmail } from "./accounts";
import { isConnectionId, recordTest, type SsoRegistry } from "./sso-connections";

// Who an SSO sign-in through the organization's own IdP stands for. The plugin has verified the IdP's answer (the
// OIDC ID token's signature, issuer and audience; the SAML response's signature, audience, recipient, validity and
// request); this decides which member and sign-in account it is. A first sign-in makes the member and the account at
// once; at every sign-in the IdP groups set the roles, through the group mappings (signIn of the access store). A sign-in
// through a connection that is still off is an admin's test: what came back is kept, and no session is made.

/** The attributes a SAML IdP sends the groups in: the common name, and those of Entra ID and of AD FS. */
export const SAML_GROUP_ATTRIBUTES = ["groups", "group", "memberOf", "http://schemas.microsoft.com/ws/2008/06/identity/claims/groups"];

/** The refusal code of a test sign-in that went through: the admin is sent back to the Access screen with it. */
export const TEST_PASSED = "SSO_TEST_PASSED";

const list = (v: unknown): string[] => (Array.isArray(v) ? v : v == null ? [] : [v]).filter((g): g is string => typeof g === "string" && g.length > 0 && g.length <= 256);

function samlGroups(attributes: Record<string, string | readonly string[]>): string[] {
  return [...new Set(SAML_GROUP_ATTRIBUTES.flatMap((name) => list(attributes[name])))].slice(0, 200);
}

/** The person as the app keeps them: a stable subject (the OIDC `sub`, or the SAML NameID under "saml:"), a handle,
 * a name, the address and the groups. */
export function personOf(input: SSOUserResolutionInput) {
  const email = normalEmail(input.providerUser.email);
  if (input.protocol === "oidc") {
    const claims = { ...input.providerClaims, ...input.verifiedIdTokenClaims };
    const who = toIdentity({ sub: input.accountKey.accountId, preferred_username: claims.preferred_username ?? email, name: input.providerUser.name || claims.name });
    return { who, email, groups: groupsOf(claims) };
  }
  const who = toIdentity({ sub: `saml:${input.accountKey.accountId}`, preferred_username: email, name: input.providerUser.name });
  return { who, email, groups: samlGroups(input.providerAttributes) };
}

const reject = (code: string, message: string): SSOUserResolution => ({ action: "reject", code, message });

/** The resolver the organization's SSO plugin calls. `db` is the organization's database outside the plugin's
 * transaction: a member and an account made here are kept even when the plugin's linking fails after. */
export async function resolveSsoUser(db: Db, org: Pick<Org, "hubApp">, registry: SsoRegistry, input: SSOUserResolutionInput): Promise<SSOUserResolution> {
  if (!isConnectionId(input.providerId)) return reject("SSO_UNKNOWN_PROVIDER", "no such connection");
  const { who, email, groups } = personOf(input);
  if (!registry.isEnabled(input.providerId)) {
    await recordTest(db, input.providerId, { at: new Date().toISOString(), ok: true, subject: who.subject, email, name: who.name, groups });
    return reject(TEST_PASSED, "the test sign-in went through; no session was made");
  }
  const member = await memberForSso(db, org, who, { email, groups });
  if (member.status === "deactivated") return reject("ACCOUNT_DEACTIVATED", "this account is deactivated");
  const access = await signIn(db, { login: member.hubLogin, name: who.name, email, groups });
  if (!access.ok) return reject("ACCOUNT_DEACTIVATED", "this account is deactivated");
  // An invitation to this person is used up by their first sign-in (signIn has written its acceptance).
  await db
    .update(invites)
    .set({ acceptedAt: new Date() })
    .where(and(eq(invites.memberId, member.id), isNull(invites.acceptedAt), isNull(invites.revokedAt)));
  let userId = member.authUserId;
  if (!userId) {
    const [held] = await db.select({ id: authUsers.id }).from(authUsers).where(sql`lower(${authUsers.email}) = ${email}`);
    const taken = held && (await db.select({ id: members.id }).from(members).where(eq(members.authUserId, held.id)))[0];
    if (taken) return reject("ACCOUNT_CONFLICT", "this address belongs to another member's account");
    userId = held?.id ?? randomBytes(24).toString("base64url");
    if (!held) await db.insert(authUsers).values({ id: userId, email, name: who.name || member.displayName, emailVerified: true });
    await db.update(members).set({ authUserId: userId }).where(eq(members.id, member.id));
  }
  return { action: "link", userId, profile: "preserve" };
}
