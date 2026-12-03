import { drizzle } from "drizzle-orm/node-postgres";
import { migrate } from "drizzle-orm/node-postgres/migrator";
import { Pool } from "pg";
import { closeControlDb, controlDb } from "../src/db/control/client";
import { BASE_PATH } from "../src/lib/auth/instance";
import { orgBaseUrl } from "../src/lib/auth/keys";
import { spUrls } from "../src/lib/auth/sso-connections";
import { rootDomainOf } from "../src/lib/config";
import { vaultFrom } from "../src/lib/connectors/vault";
import { singleOrgOf } from "../src/lib/tenant/host";
import { masterKeysFrom } from "../src/lib/tenant/keys";
import { importLegacyOrg } from "../src/lib/tenant/legacy";
import { lockDatabase, pgAdmin } from "../src/lib/tenant/provision";
import { migrateDatabase } from "../src/lib/tenant/provision-env";

// pnpm org:import [<slug>] [--name <name>] [--hub-project <project>]: bring a deployment of one organization in as an
// organization of the control plane, its data kept (src/lib/tenant/legacy.ts). It reads the deployment's own
// environment: DATABASE_URL (or ORG_DATABASE_URL), S3_BUCKET, HUB_APP_NAME (creative-workspace when unset),
// HUB_APP_SECRET, HUB_WEBHOOK_SECRET, OIDC_ISSUER, OIDC_CLIENT_ID, OIDC_CLIENT_SECRET, and CONNECTOR_MASTER_KEY for the
// connector keys sealed under it; and the platform's: CONTROL_DATABASE_URL and PLATFORM_MASTER_KEY. With
// PROVISION_DATABASE_URL it first makes the control plane's database when it is missing (a private installation, whose
// Postgres holds both). The control plane is migrated, then the organization's database. The slug is
// WORKSPACE_SINGLE_ORG when none is given. No secret and no URL is printed. Running it again changes nothing it did.
const args = process.argv.slice(2);
const slug = args.find((a, i) => !a.startsWith("--") && !args[i - 1]?.startsWith("--")) ?? singleOrgOf() ?? undefined;
const flag = (name: string) => {
  const at = args.indexOf(`--${name}`);
  return at >= 0 ? args[at + 1]?.trim() || undefined : undefined;
};
const env = process.env;
const controlUrl = env.CONTROL_DATABASE_URL;
const databaseUrl = env.ORG_DATABASE_URL || env.DATABASE_URL;
if (!slug || !controlUrl || !databaseUrl) {
  console.error(
    "usage: CONTROL_DATABASE_URL=... PLATFORM_MASTER_KEY=... DATABASE_URL=... S3_BUCKET=... HUB_APP_SECRET=... HUB_WEBHOOK_SECRET=... " +
      "[HUB_APP_NAME=creative-workspace] [OIDC_ISSUER=... OIDC_CLIENT_ID=... OIDC_CLIENT_SECRET=...] [CONNECTOR_MASTER_KEY=...] [PROVISION_DATABASE_URL=...] " +
      "pnpm org:import [<slug>] [--name <name>] [--hub-project <project>]",
  );
  process.exit(2);
}

/** Make the control plane's database, owned by the role of CONTROL_DATABASE_URL, unless it is there. */
async function ensureControlDatabase(provisionUrl: string, url: string): Promise<void> {
  const u = new URL(url);
  const name = decodeURIComponent(u.pathname.replace(/^\//, ""));
  if (!name) throw new Error("CONTROL_DATABASE_URL names no database");
  await pgAdmin(provisionUrl).ensureDatabase(name, decodeURIComponent(u.username));
}

let failed = false;
try {
  if (env.PROVISION_DATABASE_URL) await ensureControlDatabase(env.PROVISION_DATABASE_URL, controlUrl);
  const pool = new Pool({ connectionString: controlUrl, max: 1 });
  try {
    await migrate(drizzle(pool), { migrationsFolder: "drizzle-control" });
  } finally {
    await pool.end();
  }
  await lockDatabase(controlUrl);

  const oidc = env.OIDC_ISSUER?.trim() && env.OIDC_CLIENT_ID?.trim() && env.OIDC_CLIENT_SECRET?.trim();
  const report = await importLegacyOrg(
    {
      control: controlDb(controlUrl),
      master: masterKeysFrom(env),
      sessionKey: env.SESSION_KEY ?? "",
      migrate: (url) => migrateDatabase(url),
      legacyVault: env.CONNECTOR_MASTER_KEY ? vaultFrom(env) : null,
    },
    {
      slug,
      name: flag("name") ?? env.ORG_NAME?.trim() ?? slug,
      databaseUrl,
      bucket: env.S3_BUCKET ?? "",
      hubApp: env.HUB_APP_NAME?.trim() || "creative-workspace",
      hubAppSecret: env.HUB_APP_SECRET ?? "",
      webhookSecret: env.HUB_WEBHOOK_SECRET ?? "",
      hubProject: flag("hub-project") ?? (env.HUB_PROJECT?.trim() || null),
      oidc: oidc ? { issuer: env.OIDC_ISSUER!.trim(), clientId: env.OIDC_CLIENT_ID!.trim(), clientSecret: env.OIDC_CLIENT_SECRET!.trim() } : null,
    },
  );
  console.log(
    `${report.slug}: ${report.created ? "imported" : "already imported, brought up to date"}; ` +
      `${report.membersAwaitingSso} member(s) take their IdP subject at their next SSO sign-in; OIDC connection ${report.oidc}; ` +
      `${report.resealed} connector key(s) sealed under the organization's key${report.unopened ? `, ${report.unopened} that no key set here opens` : ""}`,
  );
  if (env.WORKSPACE_ROOT_DOMAIN) {
    const base = orgBaseUrl({ slug }, { rootDomain: rootDomainOf(env.WORKSPACE_ROOT_DOMAIN), publicScheme: env.WORKSPACE_PUBLIC_SCHEME === "http" ? "http" : "https", publicPort: env.WORKSPACE_PUBLIC_PORT || undefined });
    console.log(`${report.slug}: served at ${base}`);
    if (report.oidc === "on") console.log(`${report.slug}: allow this redirect URI at the IdP: ${spUrls(`${base}${BASE_PATH}`).oidcRedirectUri}`);
  }
} catch (e) {
  failed = true;
  console.error(e instanceof Error ? e.message : String(e));
} finally {
  await closeControlDb();
}
process.exit(failed ? 1 : 0);
