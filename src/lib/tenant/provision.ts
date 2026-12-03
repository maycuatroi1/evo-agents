import { and, eq, isNull, sql } from "drizzle-orm";
import { Client } from "pg";
import type { ControlDb } from "@/db/control/client";
import { orgs } from "@/db/control/schema";
import { SECRET } from "./directory";
import type { OrgStatus } from "./host";
import { newDataKey, openOptional, randomSecret, sealSecret, unwrapDataKey, type MasterKeys } from "./keys";
import { bucketPolicy, type StorageAdmin } from "./minio";

// Provisioning an organization: its data key, its own Postgres database owned by its own role (no other role may
// connect to it), the workspace's migrations run there by that role, its own bucket and an access key whose policy
// names that bucket alone. Each step is recorded in the control plane once done, and each one is safe to run again,
// so a run after a failure part way finishes what is left without making anything twice: a secret is generated and
// sealed into the control plane before it is used, and a later run reuses it.
//
// Postgres is reached with PROVISION_DATABASE_URL, a role with CREATEDB and CREATEROLE that only this path uses.

export const BASE_STEPS = ["data-key", "database", "migrations", "bucket", "bucket-key"] as const;
export type ProvisionStep = (typeof BASE_STEPS)[number];

/** The names an organization's resources take, from its slug. A slug has no underscore, so the names are distinct. */
export function orgNames(slug: string) {
  const ident = `cw_${slug.replace(/-/g, "_")}`;
  return { role: ident, database: ident, bucket: `cw-${slug}`, hubApp: `cw-${slug}` };
}

/** What provisioning asks of Postgres, through the provisioning role. */
export interface PgAdmin {
  /** Make the login role with this password, or set the password of the one already there. */
  ensureRole(role: string, password: string): Promise<void>;
  /** Make the database owned by `owner` unless it is there, and take CONNECT (and every other right) from PUBLIC. */
  ensureDatabase(database: string, owner: string): Promise<void>;
  /** The URL the app reaches `database` on as `role`. */
  databaseUrl(database: string, role: string, password: string): string;
}

export interface ProvisionDeps {
  control: ControlDb;
  master: MasterKeys;
  pg: PgAdmin;
  storage: StorageAdmin;
  /** Apply the workspace's migrations (drizzle/) to the database at this URL. */
  migrate(databaseUrl: string): Promise<void>;
}

/** Add an organization to the directory under the names provisioning gives it, unless its slug is taken. */
export async function createOrg(control: ControlDb, f: { slug: string; name: string; status?: OrgStatus }): Promise<{ id: string; created: boolean }> {
  const n = orgNames(f.slug);
  const [made] = await control
    .insert(orgs)
    .values({ slug: f.slug, name: f.name, status: f.status ?? "pending_verification", bucket: n.bucket, hubApp: n.hubApp })
    .onConflictDoNothing({ target: orgs.slug })
    .returning({ id: orgs.id });
  if (made) return { id: made.id, created: true };
  const [had] = await control.select({ id: orgs.id }).from(orgs).where(eq(orgs.slug, f.slug));
  if (!had) throw new Error(`${f.slug}: the organization cannot be added`);
  return { id: had.id, created: false };
}

async function rowOf(control: ControlDb, slug: string) {
  const [row] = await control.select().from(orgs).where(eq(orgs.slug, slug));
  if (!row) throw new Error(`${slug}: no such organization in the control plane`);
  return row;
}

/** The organization's data key, made and stored wrapped on first use. Of two runs at once, the first one stored wins. */
export async function ensureDataKey(control: ControlDb, master: MasterKeys, slug: string): Promise<Buffer> {
  let row = await rowOf(control, slug);
  if (!row.dataKey) {
    const { wrapped } = newDataKey(master, row.id);
    await control.update(orgs).set({ dataKey: wrapped, updatedAt: sql`now()` }).where(and(eq(orgs.id, row.id), isNull(orgs.dataKey)));
    row = await rowOf(control, slug);
  }
  return unwrapDataKey(master, row.id, row.dataKey!);
}

/** Seal secrets of the organization under its key into the control plane (an empty value removes one). */
export async function setOrgSecrets(
  control: ControlDb,
  master: MasterKeys,
  slug: string,
  s: { databaseUrl?: string; hubAppSecret?: string; webhookSecret?: string; bucketKey?: { accessKeyId: string; secretAccessKey: string } },
): Promise<void> {
  const key = await ensureDataKey(control, master, slug);
  const seal = (purpose: string, v: string) => (v ? sealSecret(key, purpose, v) : null);
  await control
    .update(orgs)
    .set({
      ...(s.databaseUrl !== undefined ? { sealedDatabaseUrl: seal(SECRET.databaseUrl, s.databaseUrl) } : {}),
      ...(s.hubAppSecret !== undefined ? { sealedHubAppSecret: seal(SECRET.hubAppSecret, s.hubAppSecret) } : {}),
      ...(s.webhookSecret !== undefined ? { sealedWebhookSecret: seal(SECRET.webhookSecret, s.webhookSecret) } : {}),
      ...(s.bucketKey
        ? { bucketAccessKey: s.bucketKey.accessKeyId, sealedBucketSecretKey: seal(SECRET.bucketSecretKey, s.bucketKey.secretAccessKey) }
        : {}),
      updatedAt: sql`now()`,
    })
    .where(eq(orgs.slug, slug));
}

/** An access key MinIO takes (3 to 20 characters) and its secret (40). */
const newAccessKey = () => `CW${randomSecret(15).replace(/[^A-Za-z0-9]/g, "X").toUpperCase().slice(0, 18)}`;

/** Record `step` as done for the organization (once). */
export async function markDone(control: ControlDb, slug: string, step: string): Promise<void> {
  await control
    .update(orgs)
    .set({ provisioned: sql`array_append(${orgs.provisioned}, ${step})`, updatedAt: sql`now()` })
    .where(and(eq(orgs.slug, slug), sql`NOT (${step} = ANY(${orgs.provisioned}))`));
}

/** Run the steps of provisioning the organization not done yet, in order; the steps this run did, and all done.
 * A failure stops the run where it is: the steps done stay done, and running it again finishes the rest. */
export async function provisionOrg(deps: ProvisionDeps, slug: string): Promise<{ ran: ProvisionStep[]; done: ProvisionStep[] }> {
  const { control, master } = deps;
  const ran: ProvisionStep[] = [];
  for (const step of BASE_STEPS) {
    const row = await rowOf(control, slug);
    if (row.provisioned.includes(step)) continue;
    const n = orgNames(slug);
    switch (step) {
      case "data-key":
        await ensureDataKey(control, master, slug);
        break;
      case "database": {
        const key = await ensureDataKey(control, master, slug);
        if (!row.sealedDatabaseUrl) {
          const url = deps.pg.databaseUrl(n.database, n.role, randomSecret(24));
          await control
            .update(orgs)
            .set({ sealedDatabaseUrl: sealSecret(key, SECRET.databaseUrl, url), updatedAt: sql`now()` })
            .where(and(eq(orgs.slug, slug), isNull(orgs.sealedDatabaseUrl)));
        }
        const url = openOptional(key, SECRET.databaseUrl, (await rowOf(control, slug)).sealedDatabaseUrl)!;
        await deps.pg.ensureRole(n.role, decodeURIComponent(new URL(url).password));
        await deps.pg.ensureDatabase(n.database, n.role);
        break;
      }
      case "migrations": {
        const key = await ensureDataKey(control, master, slug);
        const url = openOptional(key, SECRET.databaseUrl, row.sealedDatabaseUrl);
        if (!url) throw new Error(`${slug}: the organization has no database to migrate`);
        await deps.migrate(url);
        break;
      }
      case "bucket":
        await deps.storage.ensureBucket(row.bucket);
        break;
      case "bucket-key": {
        const key = await ensureDataKey(control, master, slug);
        if (!row.bucketAccessKey || !row.sealedBucketSecretKey) {
          await control
            .update(orgs)
            .set({ bucketAccessKey: newAccessKey(), sealedBucketSecretKey: sealSecret(key, SECRET.bucketSecretKey, randomSecret(30)), updatedAt: sql`now()` })
            .where(and(eq(orgs.slug, slug), isNull(orgs.bucketAccessKey)));
        }
        const now = await rowOf(control, slug);
        const secret = openOptional(key, SECRET.bucketSecretKey, now.sealedBucketSecretKey)!;
        await deps.storage.ensureAccessKey(now.bucketAccessKey!, secret, bucketPolicy(now.bucket));
        break;
      }
    }
    await markDone(control, slug, step);
    ran.push(step);
  }
  const done = (await rowOf(control, slug)).provisioned.filter((s): s is ProvisionStep => (BASE_STEPS as readonly string[]).includes(s));
  return { ran, done };
}

/** Postgres through the provisioning role (PROVISION_DATABASE_URL: CREATEDB and CREATEROLE, nothing more needed). Each
 * call holds one connection for its own statements. Names and the password go into DDL through pg's own escaping. */
export function pgAdmin(provisionUrl: string): PgAdmin {
  const withClient = async <T>(fn: (c: Client) => Promise<T>): Promise<T> => {
    const c = new Client({ connectionString: provisionUrl });
    await c.connect();
    try {
      return await fn(c);
    } finally {
      await c.end().catch(() => undefined);
    }
  };
  const code = (e: unknown) => (e as { code?: string }).code;
  return {
    ensureRole: (role, password) =>
      withClient(async (c) => {
        const id = c.escapeIdentifier(role);
        const pw = c.escapeLiteral(password);
        const { rowCount } = await c.query("SELECT 1 FROM pg_roles WHERE rolname = $1", [role]);
        if (!rowCount) {
          try {
            await c.query(`CREATE ROLE ${id} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION PASSWORD ${pw}`);
            return;
          } catch (e) {
            if (code(e) !== "42710") throw e;
          }
        }
        await c.query(`ALTER ROLE ${id} WITH LOGIN PASSWORD ${pw}`);
      }),
    ensureDatabase: (database, owner) =>
      withClient(async (c) => {
        const db = c.escapeIdentifier(database);
        const role = c.escapeIdentifier(owner);
        // Making a database for another owner needs the right to SET ROLE to it. Since PostgreSQL 16 the creator of a
        // role holds only ADMIN on it, so the provisioning role grants itself SET (and no inheritance) first.
        const { rows } = await c.query<{ v: string; su: boolean }>("SELECT current_setting('server_version_num') AS v, rolsuper AS su FROM pg_roles WHERE rolname = current_user");
        if (!rows[0]?.su) await c.query(Number(rows[0]?.v) >= 160000 ? `GRANT ${role} TO CURRENT_USER WITH INHERIT FALSE, SET TRUE` : `GRANT ${role} TO CURRENT_USER`);
        const { rowCount } = await c.query("SELECT 1 FROM pg_database WHERE datname = $1", [database]);
        if (!rowCount) {
          try {
            await c.query(`CREATE DATABASE ${db} OWNER ${role}`);
          } catch (e) {
            if (code(e) !== "42P04") throw e;
          }
        }
        await c.query(`ALTER DATABASE ${db} OWNER TO ${role}`);
        // The default rights of PUBLIC were granted by the owner, and only a grantor's REVOKE takes them back: one
        // by the provisioning role, which does not inherit the owner's rights, would change nothing.
        await c.query(`SET ROLE ${role}`);
        try {
          await c.query(`REVOKE ALL ON DATABASE ${db} FROM PUBLIC`);
        } finally {
          await c.query("RESET ROLE");
        }
      }),
    databaseUrl(database, role, password) {
      const u = new URL(provisionUrl);
      u.username = encodeURIComponent(role);
      u.password = encodeURIComponent(password);
      u.pathname = `/${encodeURIComponent(database)}`;
      return u.toString();
    },
  };
}

/** Take CONNECT on the database at `url` (the control plane) from PUBLIC, keeping it for the role connected, so an
 * organization's role reaches no database but its own. A role that does not own the database changes nothing. */
export async function lockDatabase(url: string): Promise<void> {
  const c = new Client({ connectionString: url });
  await c.connect();
  try {
    const { rows } = await c.query<{ d: string }>("SELECT current_database() AS d");
    const db = c.escapeIdentifier(rows[0]!.d);
    await c.query(`GRANT CONNECT ON DATABASE ${db} TO CURRENT_USER`);
    await c.query(`REVOKE ALL ON DATABASE ${db} FROM PUBLIC`);
  } finally {
    await c.end().catch(() => undefined);
  }
}
