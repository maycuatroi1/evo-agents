import { randomBytes } from "node:crypto";
import { getTableConfig, PgTable } from "drizzle-orm/pg-core";
import { drizzle } from "drizzle-orm/node-postgres";
import { migrate } from "drizzle-orm/node-postgres/migrator";
import { eq } from "drizzle-orm";
import { Client, Pool } from "pg";
import { getSignedUrl } from "@aws-sdk/s3-request-presigner";
import { GetObjectCommand, PutObjectCommand, S3Client } from "@aws-sdk/client-s3";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import * as controlSchema from "@/db/control/schema";
import * as schema from "@/db/schema";
import type { Org } from "@/lib/tenant/context";
import { dataKeyStale, KeyError, keyId, masterKeysFrom, newDataKey, openSecret, sealSecret, unwrapDataKey, wrapDataKey, type MasterKeys } from "@/lib/tenant/keys";
import { bucketPolicy, minioAdmin, policyBuckets, type StorageAdmin } from "@/lib/tenant/minio";

// Each organization has its own database and role, its own bucket and access key, and its own data key; nothing of
// one reaches another's. The pure half (keys, policies, presigned URLs) always runs. The half on PostgreSQL needs
// TEST_DATABASE_URL, a role that may create databases and roles (a superuser is fine: the test makes a provisioning
// role with CREATEDB and CREATEROLE alone and provisions with it). TEST_MINIO_URL (http://<admin key>:<secret>@host:port)
// adds a real MinIO: the key of one organization is refused at the other's bucket.

const PG = process.env.TEST_DATABASE_URL;
const MINIO = process.env.TEST_MINIO_URL;
const hex = () => randomBytes(32).toString("hex");
const MASTER = hex();
const PLATFORM_S3 = { endpoint: "http://bucket.test:9000", region: "us-east-1", accessKeyId: "PLATFORMKEY", secretAccessKey: "platform-secret" };

const h = vi.hoisted(() => ({ request: null as null | { headers: Headers } }));

vi.mock("next/headers", () => ({
  headers: () => {
    if (!h.request) throw new Error("`headers` was called outside a request scope.");
    return Promise.resolve(h.request.headers);
  },
  cookies: () => Promise.resolve({ get: () => undefined }),
}));

vi.mock("@/lib/config", async (importOriginal) => {
  const real = await importOriginal<typeof import("@/lib/config")>();
  return { ...real, config: () => ({ rootDomain: "creative.test", sessionKey: "k", s3: PLATFORM_S3, render: null }) };
});

describe("organization keys", () => {
  const master: MasterKeys = masterKeysFrom({ PLATFORM_MASTER_KEY: MASTER });

  it("wraps each organization's data key under the master key, for that organization alone", () => {
    const a = newDataKey(master, "org-a");
    expect(unwrapDataKey(master, "org-a", a.wrapped).equals(a.key)).toBe(true);
    expect(a.wrapped).not.toContain(a.key.toString("base64url"));
    expect(() => unwrapDataKey(master, "org-b", a.wrapped)).toThrow(KeyError);
    expect(() => unwrapDataKey(masterKeysFrom({ PLATFORM_MASTER_KEY: hex() }), "org-a", a.wrapped)).toThrow(/master key/);
  });

  it("seals a secret under one organization's key, for one purpose: another's key or purpose does not open it", () => {
    const a = newDataKey(master, "org-a").key;
    const b = newDataKey(master, "org-b").key;
    const sealed = sealSecret(a, "hub-app-secret", "evk_a");
    expect(sealed).not.toContain("evk_a");
    expect(sealed.startsWith(`${keyId(a)}.`)).toBe(true);
    expect(openSecret(a, "hub-app-secret", sealed)).toBe("evk_a");
    expect(() => openSecret(b, "hub-app-secret", sealed)).toThrow(KeyError);
    expect(() => openSecret(a, "webhook-secret", sealed)).toThrow(KeyError);
  });

  it("rotates the master key through PLATFORM_MASTER_KEY_PREVIOUS, rewrapping only the data keys", () => {
    const old = masterKeysFrom({ PLATFORM_MASTER_KEY: MASTER });
    const { key, wrapped } = newDataKey(old, "org-a");
    const sealed = sealSecret(key, "database-url", "postgres://cw_a:pw@db/cw_a");
    const rotated = masterKeysFrom({ PLATFORM_MASTER_KEY: hex(), PLATFORM_MASTER_KEY_PREVIOUS: MASTER });
    expect(dataKeyStale(rotated, wrapped)).toBe(true);
    const again = wrapDataKey(rotated, "org-a", unwrapDataKey(rotated, "org-a", wrapped));
    expect(dataKeyStale(rotated, again)).toBe(false);
    expect(openSecret(unwrapDataKey(masterKeysFrom({ PLATFORM_MASTER_KEY: rotated.current!.toString("hex") }), "org-a", again), "database-url", sealed)).toBe(
      "postgres://cw_a:pw@db/cw_a",
    );
  });

  it("takes CONNECTOR_MASTER_KEY as the master key of a deployment that has no PLATFORM_MASTER_KEY", () => {
    const legacy = hex();
    expect(masterKeysFrom({ CONNECTOR_MASTER_KEY: legacy }).current?.toString("hex")).toBe(legacy);
    expect(masterKeysFrom({ PLATFORM_MASTER_KEY: MASTER, CONNECTOR_MASTER_KEY: legacy }).current?.toString("hex")).toBe(MASTER);
  });

  it("seals connector keys under the organization's key: another organization's vault does not open them", async () => {
    const { orgVault } = await import("@/lib/connectors/vault");
    const a = orgVault({ dataKey: newDataKey(master, "org-a").key }, master);
    const b = orgVault({ dataKey: newDataKey(master, "org-b").key }, master);
    const sealed = a.seal("runway", { apiKey: "rk_live_a" });
    expect(a.open("runway", sealed)).toEqual({ apiKey: "rk_live_a" });
    expect(() => b.open("runway", sealed)).toThrow();
    expect(orgVault({ dataKey: null }, master).ready).toBe(false);
  });

  it("still opens a connector key sealed under the master key before the organization had a key, and calls it stale", async () => {
    const { orgVault, vaultFrom } = await import("@/lib/connectors/vault");
    const legacy = vaultFrom({ CONNECTOR_MASTER_KEY: MASTER }).seal("veo", { apiKey: "old" });
    const v = orgVault({ dataKey: newDataKey(master, "org-a").key }, master);
    expect(v.open("veo", legacy)).toEqual({ apiKey: "old" });
    expect(v.stale(legacy)).toBe(true);
    expect(v.stale(v.seal("veo", { apiKey: "new" }))).toBe(false);
  });
});

describe("organization buckets", () => {
  it("gives an organization's access key a policy that names its bucket alone", () => {
    expect(policyBuckets(bucketPolicy("cw-acme"))).toEqual(["cw-acme"]);
    expect(JSON.stringify(bucketPolicy("cw-acme"))).not.toMatch(/cw-globex|"arn:aws:s3:::\*/);
  });

  it("presigns an organization's media with its own key, never the platform's or another organization's", async () => {
    const { orgBucket } = await import("@/lib/dam/bucket");
    const a = orgBucket({ bucket: "cw-acme", bucketKey: { accessKeyId: "ACMEKEY", secretAccessKey: "acme-secret" } });
    const b = orgBucket({ bucket: "cw-globex", bucketKey: { accessKeyId: "GLOBEXKEY", secretAccessKey: "globex-secret" } });
    const url = new URL(await getSignedUrl(a.s3, new GetObjectCommand({ Bucket: a.bucket, Key: "spaces/x/y/z.png" }), { expiresIn: 60 }));
    expect(url.searchParams.get("X-Amz-Credential")).toMatch(/^ACMEKEY\//);
    expect(url.pathname.startsWith("/cw-acme/")).toBe(true);
    const other = new URL(await getSignedUrl(b.s3, new GetObjectCommand({ Bucket: b.bucket, Key: "k" }), { expiresIn: 60 }));
    expect(other.searchParams.get("X-Amz-Credential")).toMatch(/^GLOBEXKEY\//);
  });

  it("reaches the bucket of the organization the code runs for with that organization's key", async () => {
    const { runInOrg } = await import("@/lib/tenant/context");
    const { bucket } = await import("@/lib/dam/bucket");
    const org: Org = {
      id: "1",
      slug: "acme",
      name: "Acme",
      status: "active",
      databaseUrl: "postgres://db.test/acme",
      bucket: "cw-acme",
      hubApp: "cw-acme",
      hubProject: null,
      bucketKey: { accessKeyId: "ACMEKEY", secretAccessKey: "acme-secret" },
    };
    const b = await runInOrg(org, () => bucket());
    expect(b.bucket).toBe("cw-acme");
    expect((await b.s3.config.credentials()).accessKeyId).toBe("ACMEKEY");
  });
});

/** A storage admin that remembers what it was asked and can fail a call once. */
function fakeStorage() {
  const s = {
    buckets: new Set<string>(),
    keys: new Map<string, { secret: string; policy: ReturnType<typeof bucketPolicy> }>(),
    calls: [] as string[],
    failBucketOnce: false,
  };
  const admin: StorageAdmin = {
    async ensureBucket(name) {
      s.calls.push(`bucket ${name}`);
      if (s.failBucketOnce) {
        s.failBucketOnce = false;
        throw new Error("the bucket service is down");
      }
      s.buckets.add(name);
    },
    async ensureAccessKey(accessKey, secret, policy) {
      s.calls.push(`key ${accessKey}`);
      s.keys.set(accessKey, { secret, policy: policy as ReturnType<typeof bucketPolicy> });
    },
  };
  return { s, admin };
}

describe.skipIf(!PG)("organizations on PostgreSQL (TEST_DATABASE_URL)", () => {
  const run = randomBytes(3).toString("hex");
  const controlName = `cw_test_control_${run}`;
  const provRole = `cw_test_prov_${run}`;
  const provPassword = randomBytes(12).toString("hex");
  const slugA = `iso-a-${run}`;
  const slugB = `iso-b-${run}`;
  const master = masterKeysFrom({ PLATFORM_MASTER_KEY: MASTER });
  const storage = fakeStorage();
  const urlOf = (db: string, user?: string, password?: string) => {
    const u = new URL(PG!);
    u.pathname = `/${db}`;
    if (user) {
      u.username = user;
      u.password = password ?? "";
    }
    return u.toString();
  };
  const controlUrl = () => urlOf(controlName);
  let controlPool: Pool;
  let control: ReturnType<typeof drizzle<typeof controlSchema>>;
  const made = { dbs: [] as string[], roles: [] as string[] };

  const admin = async <T>(fn: (c: Client) => Promise<T>, url = PG!): Promise<T> => {
    const c = new Client({ connectionString: url });
    await c.connect();
    try {
      return await fn(c);
    } finally {
      await c.end();
    }
  };
  const tryConnect = async (url: string) => {
    const c = new Client({ connectionString: url });
    try {
      await c.connect();
      await c.query("SELECT 1");
      return "connected";
    } catch (e) {
      return (e as { code?: string }).code ?? "error";
    } finally {
      await c.end().catch(() => undefined);
    }
  };
  const deps = async () => {
    const { pgAdmin } = await import("@/lib/tenant/provision");
    const { migrateDatabase } = await import("@/lib/tenant/provision-env");
    return { control, master, pg: pgAdmin(urlOf("postgres", provRole, provPassword)), storage: storage.admin, migrate: (u: string) => migrateDatabase(u) };
  };
  const directoryOrg = async (slug: string) => {
    const { pgDirectory } = await import("@/lib/tenant/directory");
    const org = await pgDirectory(control, master).bySlug(slug);
    if (!org) throw new Error(`${slug} is not in the directory`);
    return org;
  };

  beforeAll(async () => {
    await admin(async (c) => {
      await c.query(`CREATE DATABASE ${c.escapeIdentifier(controlName)}`);
      await c.query(`CREATE ROLE ${c.escapeIdentifier(provRole)} LOGIN CREATEDB CREATEROLE PASSWORD ${c.escapeLiteral(provPassword)}`);
    });
    controlPool = new Pool({ connectionString: controlUrl(), max: 2 });
    control = drizzle(controlPool, { schema: controlSchema });
    await migrate(control, { migrationsFolder: "drizzle-control" });
    const { lockDatabase } = await import("@/lib/tenant/provision");
    await lockDatabase(controlUrl());
    const { createOrg, orgNames, provisionOrg } = await import("@/lib/tenant/provision");
    for (const slug of [slugA, slugB]) {
      await createOrg(control, { slug, name: slug.toUpperCase(), status: "active" });
      made.dbs.push(orgNames(slug).database);
      made.roles.push(orgNames(slug).role);
    }
    await provisionOrg(await deps(), slugA);
    // B's provisioning fails at its bucket the first time; the second run finishes it.
    storage.s.failBucketOnce = true;
    await expect(provisionOrg(await deps(), slugB)).rejects.toThrow(/bucket service is down/);
  }, 120_000);

  afterAll(async () => {
    const { orgPools } = await import("@/db/pools");
    await orgPools().close();
    const { closeControlDb } = await import("@/db/control/client");
    await closeControlDb();
    await controlPool?.end();
    await admin(async (c) => {
      for (const db of [...made.dbs, controlName]) await c.query(`DROP DATABASE IF EXISTS ${c.escapeIdentifier(db)} WITH (FORCE)`);
      for (const role of [...made.roles, provRole]) await c.query(`DROP ROLE IF EXISTS ${c.escapeIdentifier(role)}`).catch(() => undefined);
    });
  }, 60_000);

  it("finishes a provisioning that failed part way, without making anything twice", async () => {
    const before = (await control.select().from(controlSchema.orgs).where(eq(controlSchema.orgs.slug, slugB)))[0]!;
    expect(before.provisioned).toEqual(["data-key", "database", "migrations"]);
    const { provisionOrg } = await import("@/lib/tenant/provision");
    const again = await provisionOrg(await deps(), slugB);
    expect(again.ran).toEqual(["bucket", "bucket-key"]);
    expect(again.done).toEqual(["data-key", "database", "migrations", "bucket", "bucket-key"]);
    const after = (await control.select().from(controlSchema.orgs).where(eq(controlSchema.orgs.slug, slugB)))[0]!;
    expect(after.dataKey).toBe(before.dataKey);
    expect(after.sealedDatabaseUrl).toBe(before.sealedDatabaseUrl);
    // A third run has nothing left to do and changes nothing.
    expect((await provisionOrg(await deps(), slugB)).ran).toEqual([]);
    const counts = await admin(async (c) => ({
      roles: (await c.query("SELECT count(*)::int AS n FROM pg_roles WHERE rolname = ANY($1)", [made.roles])).rows[0].n,
      dbs: (await c.query("SELECT count(*)::int AS n FROM pg_database WHERE datname = ANY($1)", [made.dbs])).rows[0].n,
    }));
    expect(counts).toEqual({ roles: 2, dbs: 2 });
    const org = await directoryOrg(slugB);
    expect(await tryConnect(org.databaseUrl)).toBe("connected");
  });

  it("gives each organization a database owned by its own role, which is refused at another's database and at the control plane", async () => {
    const a = await directoryOrg(slugA);
    const b = await directoryOrg(slugB);
    const ua = new URL(a.databaseUrl);
    const ub = new URL(b.databaseUrl);
    expect(ua.pathname).not.toBe(ub.pathname);
    expect(ua.username).not.toBe(ub.username);
    expect(await tryConnect(a.databaseUrl)).toBe("connected");
    // A's role and password, at B's database and at the control plane: 42501, no CONNECT.
    const aAtB = new URL(a.databaseUrl);
    aAtB.pathname = ub.pathname;
    expect(await tryConnect(aAtB.toString())).toBe("42501");
    const aAtControl = new URL(a.databaseUrl);
    aAtControl.pathname = `/${controlName}`;
    expect(await tryConnect(aAtControl.toString())).toBe("42501");
    const rights = await admin(async (c) =>
      (
        await c.query(
          `SELECT d.datname, pg_get_userbyid(d.datdba) AS owner, has_database_privilege('public', d.oid, 'CONNECT') AS public_connect,
                  r.rolsuper, r.rolcreatedb, r.rolcreaterole
             FROM pg_database d JOIN pg_roles r ON r.oid = d.datdba WHERE d.datname = $1`,
          [ua.pathname.slice(1)],
        )
      ).rows[0],
    );
    expect(rights).toEqual({ datname: ua.pathname.slice(1), owner: decodeURIComponent(ua.username), public_connect: false, rolsuper: false, rolcreatedb: false, rolcreaterole: false });
  });

  it("puts every table of the workspace in each organization's database and none in the control plane", async () => {
    const tables = (Object.values(schema) as unknown[]).filter((t): t is PgTable => t instanceof PgTable).map((t) => getTableConfig(t).name).sort();
    expect(tables.length).toBeGreaterThanOrEqual(51);
    for (const slug of [slugA, slugB]) {
      const org = await directoryOrg(slug);
      const inOrg = await admin(
        async (c) => (await c.query<{ t: string; o: string }>("SELECT tablename AS t, tableowner AS o FROM pg_tables WHERE schemaname = 'public' ORDER BY 1")).rows,
        org.databaseUrl,
      );
      expect(inOrg.map((r) => r.t).sort()).toEqual(tables);
      expect(new Set(inOrg.map((r) => r.o))).toEqual(new Set([decodeURIComponent(new URL(org.databaseUrl).username)]));
    }
    const inControl = await admin(async (c) => (await c.query<{ t: string }>("SELECT tablename AS t FROM pg_tables WHERE schemaname = 'public'")).rows, controlUrl());
    // The control plane holds the directory and the platform's own sign-up, console and rate-limit tables, nothing of
    // an organization's workspace.
    const controlTables = (Object.values(controlSchema) as unknown[]).filter((t): t is PgTable => t instanceof PgTable).map((t) => getTableConfig(t).name);
    expect(inControl.map((r) => r.t).sort()).toEqual(["org_signups", "orgs", "platform_admins", "platform_keys", "platform_rate_limits", "platform_sessions"]);
    expect(inControl.map((r) => r.t).sort()).toEqual(controlTables.sort());
    expect(inControl.filter((r) => tables.includes(r.t))).toEqual([]);
  });

  it("keeps an organization's secrets sealed under its own key in the control plane", async () => {
    const [row] = await control.select().from(controlSchema.orgs).where(eq(controlSchema.orgs.slug, slugA));
    const a = await directoryOrg(slugA);
    const b = await directoryOrg(slugB);
    const password = decodeURIComponent(new URL(a.databaseUrl).password);
    expect(password.length).toBeGreaterThanOrEqual(24);
    expect(JSON.stringify(row)).not.toContain(password);
    expect(JSON.stringify(row)).not.toContain(a.bucketKey!.secretAccessKey);
    expect(() => openSecret(b.dataKey!, "database-url", row!.sealedDatabaseUrl!)).toThrow(KeyError);
    expect(openSecret(a.dataKey!, "database-url", row!.sealedDatabaseUrl!)).toBe(a.databaseUrl);
    const { setOrgSecrets } = await import("@/lib/tenant/provision");
    await setOrgSecrets(control, master, slugA, { hubAppSecret: "evk_acme_app", webhookSecret: "whsec_acme" });
    const [sealed] = await control.select().from(controlSchema.orgs).where(eq(controlSchema.orgs.slug, slugA));
    expect(JSON.stringify(sealed)).not.toMatch(/evk_acme_app|whsec_acme/);
    expect(await directoryOrg(slugA)).toMatchObject({ hubAppSecret: "evk_acme_app", webhookSecret: "whsec_acme" });
    expect((await directoryOrg(slugB)).hubAppSecret).toBeNull();
  });

  it("gives each organization its own bucket and an access key whose policy names that bucket alone", async () => {
    const a = await directoryOrg(slugA);
    const b = await directoryOrg(slugB);
    expect(a.bucket).not.toBe(b.bucket);
    expect(a.bucketKey!.accessKeyId).not.toBe(b.bucketKey!.accessKeyId);
    expect(storage.s.buckets).toEqual(new Set([a.bucket, b.bucket]));
    const keyA = storage.s.keys.get(a.bucketKey!.accessKeyId)!;
    expect(keyA.secret).toBe(a.bucketKey!.secretAccessKey);
    expect(policyBuckets(keyA.policy)).toEqual([a.bucket]);
    expect(policyBuckets(storage.s.keys.get(b.bucketKey!.accessKeyId)!.policy)).toEqual([b.bucket]);
  });

  it("never shows a request of one organization a row of the other, though both rows have the same id", async () => {
    const a = await directoryOrg(slugA);
    const b = await directoryOrg(slugB);
    const id = "00000000-0000-4000-8000-0000000000aa";
    for (const [org, name] of [
      [a, "Space of A"],
      [b, "Space of B"],
    ] as const) {
      await admin((c) => c.query("INSERT INTO spaces (id, slug, name) VALUES ($1, 'same', $2)", [id, name]), org.databaseUrl);
    }
    process.env.CONTROL_DATABASE_URL = controlUrl();
    process.env.PLATFORM_MASTER_KEY = MASTER;
    const { db } = await import("@/db/client");
    const { runInOrg } = await import("@/lib/tenant/context");
    const { ORG_HEADER } = await import("@/lib/tenant/host");
    const names = async () => (await db().select({ name: schema.spaces.name }).from(schema.spaces).where(eq(schema.spaces.id, id))).map((r) => r.name);
    // A request on A's host, then on B's: the organization comes from the header the middleware set.
    for (const [slug, name] of [
      [slugA, "Space of A"],
      [slugB, "Space of B"],
    ] as const) {
      h.request = { headers: new Headers({ [ORG_HEADER]: slug }) };
      expect(await names()).toEqual([name]);
      expect(await db().transaction(async (tx) => (await tx.select({ name: schema.spaces.name }).from(schema.spaces)).map((r) => r.name))).toEqual([name]);
    }
    h.request = null;
    // A worker in each organization's context.
    expect(await runInOrg(a, names)).toEqual(["Space of A"]);
    expect(await runInOrg(b, names)).toEqual(["Space of B"]);
  });
});

describe.skipIf(!MINIO)("organization buckets on MinIO (TEST_MINIO_URL)", () => {
  const u = new URL(MINIO ?? "http://x:y@localhost");
  const access = { endpoint: `${u.protocol}//${u.host}`, region: "us-east-1", accessKeyId: decodeURIComponent(u.username), secretAccessKey: decodeURIComponent(u.password) };
  const s3Of = (k: { accessKeyId: string; secretAccessKey: string }) =>
    new S3Client({ endpoint: access.endpoint, region: access.region, forcePathStyle: true, credentials: k });
  const run = randomBytes(3).toString("hex");
  const keyOf = (n: string) => ({ accessKeyId: `CWT${run}${n}`.toUpperCase().slice(0, 20), secretAccessKey: randomBytes(20).toString("hex") });

  it("makes each bucket and key once, and refuses one organization's key at the other's bucket", async () => {
    const adm = minioAdmin(access, s3Of(access));
    const a = { bucket: `cw-mt-a-${run}`, key: keyOf("A") };
    const b = { bucket: `cw-mt-b-${run}`, key: keyOf("B") };
    for (const o of [a, b, a]) {
      await adm.ensureBucket(o.bucket);
      await adm.ensureAccessKey(o.key.accessKeyId, o.key.secretAccessKey, bucketPolicy(o.bucket));
    }
    const sa = s3Of(a.key);
    await sa.send(new PutObjectCommand({ Bucket: a.bucket, Key: "x.txt", Body: "a" }));
    await expect(sa.send(new PutObjectCommand({ Bucket: b.bucket, Key: "x.txt", Body: "a" }))).rejects.toMatchObject({ name: "AccessDenied" });
    await expect(sa.send(new GetObjectCommand({ Bucket: b.bucket, Key: "x.txt" }))).rejects.toMatchObject({ name: "AccessDenied" });
    const url = await getSignedUrl(sa, new GetObjectCommand({ Bucket: a.bucket, Key: "x.txt" }), { expiresIn: 60 });
    expect(await (await fetch(url)).text()).toBe("a");
  }, 60_000);
});
