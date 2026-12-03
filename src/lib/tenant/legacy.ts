import { and, eq, isNotNull, isNull, sql } from "drizzle-orm";
import { drizzle } from "drizzle-orm/node-postgres";
import { Pool } from "pg";
import type { Db } from "@/db/client";
import type { ControlDb } from "@/db/control/client";
import { orgs } from "@/db/control/schema";
import * as schema from "@/db/schema";
import { connectorKeys, driveImports, members, ssoConnections } from "@/db/schema";
import { orgKeyMaterial } from "../auth/keys";
import { saveOidc, setConnectionEnabled } from "../auth/sso-connections";
import { orgVault, type SealedKey, type Vault } from "../connectors/vault";
import { vaultId } from "../drive/store";
import type { Org } from "./context";
import { pgDirectory } from "./directory";
import { SLUG } from "./host";
import { keyId, type MasterKeys } from "./keys";
import { ensureDataKey, markDone, setOrgSecrets } from "./provision";

// The legacy import: a deployment of one organization (one database, one bucket, the hub app creative-workspace and
// its secrets, OIDC_* in its environment) becomes an organization of the control plane, its data kept as it is.
//
// - The workspace's migrations run on its database: they add the sign-in tables (Better Auth's, the invitations, the
//   SSO connections) and change no row already there.
// - Its database, bucket, hub app (under the same name, so every hub login and grant stays) and hub secrets go into
//   the directory, the secrets sealed under the organization's new data key.
// - OIDC_* becomes the organization's own OIDC connection, turned on: its people signed in through it until now.
// - Its members from before sign-in accounts have no hub subject on their row. The hub knows each of them by their
//   IdP's `sub`, under (creative-workspace, sub): the first SSO sign-in finds the member by address or handle and fixes
//   that `sub` (src/lib/auth/accounts.ts), so it reaches the same hub login. Until then they are marked to wait for it,
//   so no other subject (one of a password account) is sent and refused with 409 on the login their `sub` holds.
// - The connector keys and drive credentials sealed under CONNECTOR_MASTER_KEY are sealed again under the
//   organization's key, so they still open once the platform's master key is another one.
//
// Every step is safe to run again: a second run changes nothing it already did.

/** The steps the import records in the control plane (orgs.provisioned). */
export const LEGACY_STEPS = { members: "legacy-members", done: "legacy-import" } as const;

/** Who the import's changes are written by in the organization's audit log. */
export const IMPORT_ACTOR = { login: "org-import", name: "Legacy import" };

export interface LegacyInstall {
  slug: string;
  name: string;
  /** DATABASE_URL of the deployment. */
  databaseUrl: string;
  /** S3_BUCKET of the deployment, which the platform's S3 keys reach. */
  bucket: string;
  /** HUB_APP_NAME (creative-workspace) and HUB_APP_SECRET. */
  hubApp: string;
  hubAppSecret: string;
  /** HUB_WEBHOOK_SECRET. */
  webhookSecret: string;
  hubProject?: string | null;
  /** OIDC_ISSUER, OIDC_CLIENT_ID and OIDC_CLIENT_SECRET, when the deployment had them. */
  oidc?: { issuer: string; clientId: string; clientSecret: string } | null;
}

export interface ImportDeps {
  control: ControlDb;
  master: MasterKeys;
  /** SESSION_KEY: the organization's key material falls back on it only without a data key, which the import makes. */
  sessionKey: string;
  /** Apply the workspace's migrations (drizzle/) to the database at this URL. */
  migrate(databaseUrl: string): Promise<void>;
  /** The vault of the deployment's own master keys (CONNECTOR_MASTER_KEY and its previous one), if it had them. */
  legacyVault?: Vault | null;
}

export interface ImportReport {
  slug: string;
  /** Whether this run added the organization to the directory (false: it was there from an earlier run). */
  created: boolean;
  /** The members marked to take their IdP's subject at their first SSO sign-in (this run). */
  membersAwaitingSso: number;
  oidc: "on" | "absent";
  /** Connector keys and drive credentials sealed again under the organization's key, and those neither key opened. */
  resealed: number;
  unopened: number;
}

export class ImportError extends Error {}

function check(input: LegacyInstall): void {
  if (!SLUG.test(input.slug)) throw new ImportError(`${input.slug}: not a slug (a-z, 0-9 and -, 2 to 36 characters)`);
  if (!input.name.trim()) throw new ImportError("the organization needs a name");
  if (!input.databaseUrl) throw new ImportError("the deployment's database URL is required (DATABASE_URL)");
  if (!input.bucket) throw new ImportError("the deployment's bucket is required (S3_BUCKET)");
  if (!input.hubApp) throw new ImportError("the deployment's hub app is required (HUB_APP_NAME)");
  if (!input.hubAppSecret) throw new ImportError("the hub app's secret is required (HUB_APP_SECRET)");
  if (!input.webhookSecret) throw new ImportError("the webhook secret is required (HUB_WEBHOOK_SECRET)");
}

/** Bring a deployment of one organization in as an organization of the control plane. */
export async function importLegacyOrg(deps: ImportDeps, input: LegacyInstall): Promise<ImportReport> {
  check(input);
  if (!deps.master.current) throw new ImportError("PLATFORM_MASTER_KEY is not set: the organization's secrets cannot be sealed");
  const [held] = await deps.control.select().from(orgs).where(eq(orgs.slug, input.slug));
  if (held?.status === "pending_verification") throw new ImportError(`${input.slug}: this slug is held by a sign-up`);
  if (held && !held.provisioned.includes(LEGACY_STEPS.members) && !held.provisioned.includes(LEGACY_STEPS.done) && held.provisioned.length > 0) {
    throw new ImportError(`${input.slug}: this slug is another organization's`);
  }

  // The new tables first: a migration that fails leaves nothing in the directory.
  await deps.migrate(input.databaseUrl);

  const row = { name: input.name.trim(), bucket: input.bucket, hubApp: input.hubApp, hubProject: input.hubProject ?? held?.hubProject ?? null };
  if (held) {
    await deps.control.update(orgs).set({ ...row, updatedAt: sql`now()` }).where(eq(orgs.slug, input.slug));
  } else {
    // Active and approved: the deployment's AI ran before, under the budgets it already has.
    await deps.control
      .insert(orgs)
      .values({ slug: input.slug, ...row, status: "active", approvedAt: new Date() })
      .onConflictDoUpdate({ target: orgs.slug, set: { ...row, updatedAt: sql`now()` } });
  }
  await ensureDataKey(deps.control, deps.master, input.slug);
  await setOrgSecrets(deps.control, deps.master, input.slug, {
    databaseUrl: input.databaseUrl,
    hubAppSecret: input.hubAppSecret,
    webhookSecret: input.webhookSecret,
  });
  const org = await pgDirectory(deps.control, deps.master).bySlug(input.slug);
  if (!org?.dataKey) throw new ImportError(`${input.slug}: the organization's key cannot be opened`);

  const pool = new Pool({ connectionString: input.databaseUrl, max: 1 });
  try {
    const db: Db = drizzle(pool, { schema });
    const steps = (await deps.control.select({ p: orgs.provisioned }).from(orgs).where(eq(orgs.slug, input.slug)))[0]?.p ?? [];
    let membersAwaitingSso = 0;
    if (!steps.includes(LEGACY_STEPS.members)) {
      // Only at the first import: a member made after it (by invitation) has no subject yet either, and takes one of
      // their own account.
      const marked = await db
        .update(members)
        .set({ awaitsIdpSubject: true })
        .where(and(isNull(members.hubSubject), isNull(members.authUserId)))
        .returning({ id: members.id });
      membersAwaitingSso = marked.length;
      await markDone(deps.control, input.slug, LEGACY_STEPS.members);
    }
    const oidc = input.oidc ? await importOidc(db, org, deps.sessionKey, input.oidc) : "absent";
    const { resealed, unopened } = await resealKeys(db, org, deps);
    await markDone(deps.control, input.slug, LEGACY_STEPS.done);
    return { slug: input.slug, created: !held, membersAwaitingSso, oidc, resealed, unopened };
  } finally {
    await pool.end();
  }
}

type OrgDb = Db;

/** OIDC_* as the organization's OIDC connection, on. Its people signed in through this provider until now, so it
 * counts as tested; the redirect URI the provider allows must become the connection's own (docs/ops-handover.md). */
async function importOidc(db: OrgDb, org: Org, sessionKey: string, oidc: NonNullable<LegacyInstall["oidc"]>): Promise<"on"> {
  await saveOidc(db, orgKeyMaterial(org, sessionKey), IMPORT_ACTOR, oidc);
  const [conn] = await db.select().from(ssoConnections).where(eq(ssoConnections.id, "oidc"));
  if (!conn?.enabled) {
    if (!conn?.lastTest?.ok) {
      await db
        .update(ssoConnections)
        .set({ lastTest: { at: new Date().toISOString(), ok: true, name: "OIDC_* of the deployment of one organization" } })
        .where(eq(ssoConnections.id, "oidc"));
    }
    await setConnectionEnabled(db, IMPORT_ACTOR, "oidc", true);
  }
  return "on";
}

/** Seal again under the organization's key every connector key and drive credential sealed under another key. */
async function resealKeys(db: OrgDb, org: Org, deps: ImportDeps): Promise<{ resealed: number; unopened: number }> {
  const target = orgVault(org, deps.master);
  const own = keyId(org.dataKey!);
  const open = (id: string, sealed: SealedKey): Record<string, string> | null => {
    for (const v of [target, deps.legacyVault]) {
      if (!v) continue;
      try {
        return v.open(id, sealed);
      } catch {
        // Not this vault's key: try the next.
      }
    }
    return null;
  };
  let resealed = 0;
  let unopened = 0;
  for (const k of await db.select().from(connectorKeys)) {
    if (k.masterId === own) continue;
    const plain = open(k.connector, k);
    if (!plain) {
      unopened += 1;
      continue;
    }
    const next = target.seal(k.connector, plain);
    await db.update(connectorKeys).set({ box: next.box, masterId: next.masterId }).where(eq(connectorKeys.connector, k.connector));
    resealed += 1;
  }
  for (const imp of await db.select({ id: driveImports.id, credential: driveImports.credential }).from(driveImports).where(isNotNull(driveImports.credential))) {
    if (!imp.credential || imp.credential.masterId === own) continue;
    const plain = open(vaultId(imp.id), imp.credential);
    if (!plain) {
      unopened += 1;
      continue;
    }
    await db.update(driveImports).set({ credential: target.seal(vaultId(imp.id), plain) }).where(eq(driveImports.id, imp.id));
    resealed += 1;
  }
  return { resealed, unopened };
}
