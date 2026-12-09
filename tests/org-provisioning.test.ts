import { randomBytes } from "node:crypto";
import { eq } from "drizzle-orm";
import { drizzle } from "drizzle-orm/node-postgres";
import { migrate } from "drizzle-orm/node-postgres/migrator";
import { Client, Pool } from "pg";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import * as controlSchema from "@/db/control/schema";
import * as schema from "@/db/schema";
import { HubError } from "@/lib/hub";
import type { DlpPolicy, HubRole, HubWebhook, PlatformHub, ProviderAccount, Registration } from "@/lib/platform/hub-admin";
import { base32Encode, matchTotp, stepOf, totpAt } from "@/lib/platform/totp";
import { masterKeysFrom } from "@/lib/tenant/keys";
import type { StorageAdmin } from "@/lib/tenant/minio";

// The platform's console: its admins (made by a command, signing in with a password and a TOTP code), and its approval
// of a signed-up organization, which makes the organization's hub app, project, DLP policy, webhook, grants, worker
// entry and budget with the platform's hub admin token, each once, however many times it runs. A fake hub stands in
// for evo-agents. The pure half always runs; the half on PostgreSQL needs TEST_DATABASE_URL.

const PG = process.env.TEST_DATABASE_URL;

vi.mock("next/headers", () => ({
  headers: () => {
    throw new Error("`headers` was called outside a request scope.");
  },
  cookies: () => Promise.resolve({ get: () => undefined }),
}));
vi.mock("@/lib/config", async (importOriginal) => {
  const real = await importOriginal<typeof import("@/lib/config")>();
  return { ...real, config: () => ({ rootDomain: "creative.test", sessionKey: "k", s3: null, render: null }) };
});

/** A hub that keeps what it was asked in memory, with the real hub's rules for app names, and can fail a call once. */
function fakeHub(worker: string) {
  const s = {
    apps: new Map<string, { secret: string; revoked: boolean }>(),
    projects: new Map<string, Registration>(),
    dlp: new Map<string, DlpPolicy>(),
    hooks: new Map<string, (HubWebhook & { secret: string })[]>(),
    grants: new Map<string, { role: HubRole; maxLevel: string }>(),
    workers: new Map<string, string[]>([[worker, ["ops"]]]),
    accounts: new Map<string, ProviderAccount>(),
    calls: [] as string[],
    failOnce: null as null | string,
  };
  const call = (name: string) => {
    s.calls.push(name);
    if (s.failOnce === name) {
      s.failOnce = null;
      throw new Error(`the hub is down at ${name}`);
    }
  };
  // The real hub refuses a project's own routes (DLP policy, webhooks) to a login with no grant on it, hub admin or not.
  const granted = (project: string) => {
    if (!s.grants.has(`${project}/platform-ops`)) throw new HubError(403, `platform-ops has no grant on ${project}`);
  };
  let n = 0;
  const hub: PlatformHub = {
    async whoami() {
      call("whoami");
      return { login: "platform-ops", admin: true };
    },
    async createApp(name) {
      call("createApp");
      if (s.apps.has(name)) return null; // names are kept for good, revoked ones too
      const secret = `app-secret-${++n}`;
      s.apps.set(name, { secret, revoked: false });
      return { name, secret };
    },
    async revokeApp(name) {
      call("revokeApp");
      const app = s.apps.get(name);
      if (!app || app.revoked) return false;
      app.revoked = true;
      return true;
    },
    async registerProject(project, reg) {
      call("registerProject");
      s.projects.set(project, reg);
    },
    async putDlpPolicy(project, policy) {
      call("putDlpPolicy");
      granted(project);
      s.dlp.set(project, policy);
    },
    async listWebhooks(project) {
      call("listWebhooks");
      granted(project);
      return (s.hooks.get(project) ?? []).map((w) => ({ id: w.id, url: w.url, events: w.events, active: w.active }));
    },
    async createWebhook(project, hook) {
      call("createWebhook");
      granted(project);
      const made = { id: ++n, ...hook, secret: `hook-secret-${n}` };
      s.hooks.set(project, [...(s.hooks.get(project) ?? []), made]);
      return made;
    },
    async rotateWebhookSecret(project, id) {
      call("rotateWebhookSecret");
      granted(project);
      const hook = (s.hooks.get(project) ?? []).find((w) => w.id === id)!;
      hook.secret = `hook-secret-${++n}`;
      return hook.secret;
    },
    async workerProjects(id) {
      call("workerProjects");
      return [...(s.workers.get(id) ?? [])];
    },
    async setWorkerProjects(id, projects) {
      call("setWorkerProjects");
      s.workers.set(id, [...projects]);
    },
    async putGrant(project, login, role, maxLevel) {
      call("putGrant");
      s.grants.set(`${project}/${login}`, { role, maxLevel });
    },
    async providerAccount(name) {
      call("providerAccount");
      return s.accounts.get(name) ?? null;
    },
    async putProviderAccount(name, account) {
      call("putProviderAccount");
      account.projects.forEach(granted);
      s.accounts.set(name, account);
    },
    async setProviderAccountProjects(name, projects) {
      call("setProviderAccountProjects");
      projects.forEach(granted);
      s.accounts.get(name)!.projects = projects;
    },
  };
  return { s, hub };
}

describe("platform admins' TOTP", () => {
  // RFC 6238's SHA-1 key, "12345678901234567890".
  const rfc = base32Encode(Buffer.from("12345678901234567890"));

  it("gives RFC 6238's codes", () => {
    expect(rfc).toBe("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ");
    expect(totpAt(rfc, stepOf(59_000))).toBe("287082");
    expect(totpAt(rfc, stepOf(1_111_111_109_000))).toBe("081804");
    expect(totpAt(rfc, stepOf(1_234_567_890_000))).toBe("005924");
  });

  it("takes a code one step either side of now, and no further", () => {
    const now = 1_234_567_890_000;
    const at = stepOf(now);
    expect(matchTotp(rfc, totpAt(rfc, at), now)).toBe(at);
    expect(matchTotp(rfc, totpAt(rfc, at - 1), now)).toBe(at - 1);
    expect(matchTotp(rfc, totpAt(rfc, at + 1), now)).toBe(at + 1);
    expect(matchTotp(rfc, totpAt(rfc, at - 2), now)).toBeNull();
    expect(matchTotp(rfc, "12345", now)).toBeNull();
  });
});

describe("the project an approval registers", () => {
  it("runs the platform's grant before the project's routes the hub refuses without one", async () => {
    const { HUB_STEPS } = await import("@/lib/platform/approve");
    const at = (step: (typeof HUB_STEPS)[number]) => HUB_STEPS.indexOf(step);
    expect(at("grants")).toBeGreaterThan(at("hub-project"));
    expect(at("grants")).toBeLessThan(at("dlp-policy"));
    expect(at("grants")).toBeLessThan(at("webhook"));
  });

  it("carries a hub sink: the preset's, else evo-hub clearing the top level", async () => {
    const { withHubSink } = await import("@/lib/platform/approve");
    const reg: Registration = {
      levels: ["public", "secret"],
      locations: ["global"],
      default_label: { level: "public" },
      harness: { name: "cw-a", workspace: "~/saas", path: "cw-a" },
    };
    expect(withHubSink(reg).sinks).toEqual([{ id: "evo-hub", kind: "hub", clearance: { level: "secret" } }]);
    const agent = { id: "claude-code@anthropic", kind: "agent-session" as const, clearance: { level: "public" } };
    expect(withHubSink({ ...reg, sinks: [agent] }).sinks).toEqual([agent, { id: "evo-hub", kind: "hub", clearance: { level: "secret" } }]);
    const own = { id: "own-hub", kind: "hub" as const, clearance: { level: "public" } };
    expect(withHubSink({ ...reg, sinks: [own] }).sinks).toEqual([own]);
  });
});

describe("the platform's hub client", () => {
  it("calls the provisioning routes of the seam with the admin token, and reads 409 and 404 as answers", async () => {
    const { platformHub } = await import("@/lib/platform/hub-admin");
    const seen: { method: string; url: string; auth: string | null; body: unknown }[] = [];
    const answers: Record<string, [number, unknown]> = {
      "POST /v1/admin/auth-apps": [409, { detail: "exists" }],
      "DELETE /v1/admin/auth-apps/cw-acme": [404, { detail: "none" }],
      "GET /v1/workers/w%2F1": [200, { id: "w/1", projects: ["ops"] }],
      "POST /v1/projects/cw-acme/webhooks/7/rotate-secret": [200, { secret: "s" }],
    };
    const fetcher = (async (url: string, init: RequestInit) => {
      const u = new URL(url);
      const key = `${init.method} ${u.pathname}`;
      seen.push({ method: init.method!, url: u.pathname, auth: new Headers(init.headers).get("authorization"), body: init.body ? JSON.parse(String(init.body)) : undefined });
      const [status, body] = answers[key] ?? [200, {}];
      return Response.json(body, { status });
    }) as typeof fetch;
    const hub = platformHub({ hubUrl: "https://hub.test", adminToken: "admin-token", workerId: "w/1", fetch: fetcher });
    expect(await hub.createApp("cw-acme")).toBeNull();
    expect(await hub.revokeApp("cw-acme")).toBe(false);
    expect(await hub.workerProjects("w/1")).toEqual(["ops"]);
    await hub.setWorkerProjects("w/1", ["ops", "cw-acme"]);
    await hub.putGrant("cw-acme", "mai_cw-acme", "writer", "secret");
    expect(await hub.rotateWebhookSecret("cw-acme", 7)).toBe("s");
    expect(seen.every((c) => c.auth === "Bearer admin-token")).toBe(true);
    expect(seen.map((c) => `${c.method} ${c.url}`)).toEqual([
      "POST /v1/admin/auth-apps",
      "DELETE /v1/admin/auth-apps/cw-acme",
      "GET /v1/workers/w%2F1",
      "PATCH /v1/workers/w%2F1",
      "PUT /v1/admin/projects/cw-acme/grants/mai_cw-acme",
      "POST /v1/projects/cw-acme/webhooks/7/rotate-secret",
    ]);
    expect(seen[3]!.body).toEqual({ projects: ["ops", "cw-acme"] });
    expect(seen[4]!.body).toEqual({ role: "writer", max_level: "secret" });
  });

  it("is made from the environment only with the admin token and the SaaS worker", async () => {
    const { platformHubFrom } = await import("@/lib/platform/hub-admin");
    expect(() => platformHubFrom({ HUB_URL: "https://hub.test", SAAS_WORKER_ID: "w" })).toThrow(/HUB_ADMIN_TOKEN/);
    expect(() => platformHubFrom({ HUB_URL: "https://hub.test", HUB_ADMIN_TOKEN: "t" })).toThrow(/SAAS_WORKER_ID/);
    expect(platformHubFrom({ HUB_URL: "https://hub.test/", HUB_ADMIN_TOKEN: "t", SAAS_WORKER_ID: "w" }).hubUrl).toBe("https://hub.test");
  });
});

const storage: StorageAdmin = { async ensureBucket() {}, async ensureAccessKey() {} };

describe.skipIf(!PG)("approving and suspending organizations on PostgreSQL (TEST_DATABASE_URL)", () => {
  const run = randomBytes(3).toString("hex");
  const controlName = `cw_test_platform_${run}`;
  const provRole = `cw_test_prov_pl_${run}`;
  const provPassword = randomBytes(12).toString("hex");
  const slug = `pl-${run}`;
  const project = `cw-${slug}`;
  const WORKER = "saas-worker";
  const master = masterKeysFrom({ PLATFORM_MASTER_KEY: randomBytes(32).toString("hex") });
  const fake = fakeHub(WORKER);
  const made = { dbs: [] as string[], roles: [] as string[] };
  const forgotten: string[] = [];
  const urlOf = (db: string, user?: string, password?: string) => {
    const u = new URL(PG!);
    u.pathname = `/${db}`;
    if (user) {
      u.username = user;
      u.password = password ?? "";
    }
    return u.toString();
  };
  let controlPool: Pool;
  let control: ReturnType<typeof drizzle<typeof controlSchema>>;
  const admin = async <T>(fn: (c: Client) => Promise<T>): Promise<T> => {
    const c = new Client({ connectionString: PG });
    await c.connect();
    try {
      return await fn(c);
    } finally {
      await c.end();
    }
  };
  const deps = async () => {
    const { pgAdmin } = await import("@/lib/tenant/provision");
    const { migrateDatabase } = await import("@/lib/tenant/provision-env");
    return {
      provision: { control, master, pg: pgAdmin(urlOf("postgres", provRole, provPassword)), storage, migrate: (u: string) => migrateDatabase(u) },
      hub: fake.hub,
      workerId: WORKER,
      orgUrl: (s: string) => `https://${s}.creative.test/`,
      forget: (s: string) => void forgotten.push(s),
    };
  };
  const rowOf = async (s: string) => (await control.select().from(controlSchema.orgs).where(eq(controlSchema.orgs.slug, s)))[0]!;
  const withOrgDb = async <T>(fn: (db: ReturnType<typeof drizzle<typeof schema>>) => Promise<T>): Promise<T> => {
    const { pgDirectory } = await import("@/lib/tenant/directory");
    const org = (await pgDirectory(control, master).bySlug(slug))!;
    const db = drizzle(new Pool({ connectionString: org.databaseUrl!, max: 1 }), { schema });
    try {
      return await fn(db);
    } finally {
      await db.$client.end();
    }
  };

  beforeAll(async () => {
    await admin(async (c) => {
      await c.query(`CREATE DATABASE ${c.escapeIdentifier(controlName)}`);
      await c.query(`CREATE ROLE ${c.escapeIdentifier(provRole)} LOGIN CREATEDB CREATEROLE PASSWORD ${c.escapeLiteral(provPassword)}`);
    });
    controlPool = new Pool({ connectionString: urlOf(controlName), max: 2 });
    control = drizzle(controlPool, { schema: controlSchema });
    await migrate(control, { migrationsFolder: "drizzle-control" });
    const { createOrg, orgNames, provisionOrg } = await import("@/lib/tenant/provision");
    made.dbs.push(orgNames(slug).database);
    made.roles.push(orgNames(slug).role);
    await createOrg(control, { slug, name: "Platform Test", status: "pending_approval" });
    await provisionOrg((await deps()).provision, slug);
    await withOrgDb((db) =>
      db.insert(schema.members).values([
        { hubLogin: `owner_${project}`, displayName: "Owner", workspaceRole: "admin", status: "active", source: "invite" },
        { hubLogin: `mai_${project}`, displayName: "Mai", workspaceRole: "author", status: "active", source: "invite" },
        { hubLogin: `lan_${project}`, displayName: "Lan", workspaceRole: "reader", status: "active", source: "invite" },
        { hubLogin: `gone_${project}`, displayName: "Gone", workspaceRole: "author", status: "deactivated", source: "invite" },
      ]),
    );
  }, 120_000);

  afterAll(async () => {
    const { orgPools } = await import("@/db/pools");
    await orgPools().close();
    await controlPool?.end();
    await admin(async (c) => {
      for (const db of [...made.dbs, controlName]) await c.query(`DROP DATABASE IF EXISTS ${c.escapeIdentifier(db)} WITH (FORCE)`);
      for (const role of [...made.roles, provRole]) await c.query(`DROP ROLE IF EXISTS ${c.escapeIdentifier(role)}`).catch(() => undefined);
    });
  }, 60_000);

  it("lists the organizations and their status, without secrets", async () => {
    const { listOrgs } = await import("@/lib/platform/approve");
    const list = await listOrgs(control);
    expect(list.map((o) => [o.slug, o.status])).toContainEqual([slug, "pending_approval"]);
    expect(JSON.stringify(list)).not.toMatch(/sealed|dataKey|secret/i);
  });

  it("refuses a budget that is not a positive amount", async () => {
    const { approveOrg } = await import("@/lib/platform/approve");
    await expect(approveOrg(await deps(), slug, { budgetUsd: 0 })).rejects.toMatchObject({ status: 400 });
    await expect(approveOrg(await deps(), slug, { budgetUsd: Number.NaN })).rejects.toMatchObject({ status: 400 });
    expect(fake.s.calls).toEqual([]);
  });

  it("finishes an approval that failed part way, making nothing twice", async () => {
    const { approveOrg, HUB_STEPS } = await import("@/lib/platform/approve");
    fake.s.failOnce = "setWorkerProjects";
    await expect(approveOrg(await deps(), slug, { budgetUsd: 120 })).rejects.toThrow(/hub is down/);
    const half = await rowOf(slug);
    expect(half.status).toBe("pending_approval");
    expect(half.provisioned).toEqual(expect.arrayContaining(["hub-app", "hub-project", "dlp-policy", "webhook", "grants"]));
    expect(half.provisioned).not.toContain("worker");

    const again = await approveOrg(await deps(), slug, { budgetUsd: 120 });
    expect(again.ran).toEqual(["worker", "budget"]);
    expect((await approveOrg(await deps(), slug, { budgetUsd: 120 })).ran).toEqual([]);

    const row = await rowOf(slug);
    expect(row.status).toBe("active");
    expect(row.approvedAt).not.toBeNull();
    expect(row.hubProject).toBe(project);
    expect(row.provisioned).toEqual(expect.arrayContaining([...HUB_STEPS]));
    expect(forgotten).toContain(slug);

    // One app, its secret sealed; one project from the preset, its DLP policy from the template; one webhook to the
    // organization's subdomain, its secret sealed.
    const count = (name: string) => fake.s.calls.filter((c) => c === name).length;
    expect(count("createApp")).toBe(1);
    expect(count("createWebhook")).toBe(1);
    expect([...fake.s.apps.keys()]).toEqual([project]);
    expect(fake.s.projects.get(project)).toMatchObject({ harness: { name: project }, default_label: { level: "internal" } });
    // Its hub sink, without which the hub answers 404 to the project's task runs, clears the top level.
    expect(fake.s.projects.get(project)!.sinks).toEqual([{ id: "evo-hub", kind: "hub", clearance: { level: "secret" } }]);
    // The platform's grant comes before the project's routes the hub refuses without one.
    expect(fake.s.calls.indexOf("putGrant")).toBeLessThan(fake.s.calls.indexOf("putDlpPolicy"));
    expect(fake.s.dlp.get(project)).toMatchObject({ mode: "redact" });
    expect(fake.s.dlp.get(project)).not.toHaveProperty("$comment");
    const hooks = fake.s.hooks.get(project)!;
    expect(hooks).toHaveLength(1);
    expect(hooks[0]!.url).toBe(`https://${slug}.creative.test/api/webhooks/hub`);
    const { pgDirectory } = await import("@/lib/tenant/directory");
    const org = (await pgDirectory(control, master).bySlug(slug))!;
    expect(org.hubAppSecret).toBe(fake.s.apps.get(project)!.secret);
    expect(org.webhookSecret).toBe(hooks[0]!.secret);
    expect(org.status).toBe("active");

    // The platform's own login and each active member, on the organization's project alone.
    const top = fake.s.projects.get(project)!.levels.at(-1)!;
    const bottom = fake.s.projects.get(project)!.levels[0]!;
    expect(Object.fromEntries(fake.s.grants)).toEqual({
      [`${project}/platform-ops`]: { role: "admin", maxLevel: top },
      [`${project}/owner_${project}`]: { role: "admin", maxLevel: top },
      [`${project}/mai_${project}`]: { role: "writer", maxLevel: top },
      [`${project}/lan_${project}`]: { role: "reader", maxLevel: bottom },
    });
    // Added to the SaaS worker once, next to what it had.
    expect(fake.s.workers.get(WORKER)).toEqual(["ops", project]);
    // The monthly cap as the console set it.
    const budgets = await withOrgDb((db) => db.select().from(schema.budgets));
    expect(budgets).toEqual([expect.objectContaining({ level: "workspace", subject: "", period: "month", limitUsd: 120, updatedBy: "platform" })]);
  }, 120_000);

  it("keeps the webhook when its secret is sealed, and rotates it when the control plane lost it", async () => {
    const { approveOrg } = await import("@/lib/platform/approve");
    const before = fake.s.hooks.get(project)![0]!.secret;
    await control
      .update(controlSchema.orgs)
      .set({ provisioned: (await rowOf(slug)).provisioned.filter((s) => s !== "webhook"), sealedWebhookSecret: null })
      .where(eq(controlSchema.orgs.slug, slug));
    expect((await approveOrg(await deps(), slug)).ran).toEqual(["webhook"]);
    const hooks = fake.s.hooks.get(project)!;
    expect(hooks).toHaveLength(1);
    expect(hooks[0]!.secret).not.toBe(before);
    const { pgDirectory } = await import("@/lib/tenant/directory");
    expect((await pgDirectory(control, master).bySlug(slug))!.webhookSecret).toBe(hooks[0]!.secret);
  });

  it("suspends: the subdomain refuses sign-in and the hub app is revoked; approval does not undo it", async () => {
    const { approveOrg, suspendOrg } = await import("@/lib/platform/approve");
    const { routeRequest } = await import("@/lib/tenant/host");
    const statusOf = async () => (await rowOf(slug)).status;
    expect(await routeRequest(`${slug}.creative.test`, "/sign-in", "creative.test", statusOf)).toEqual({ action: "org", slug });
    await suspendOrg({ control, hub: fake.hub, forget: (s) => void forgotten.push(s) }, slug);
    const row = await rowOf(slug);
    expect(row.status).toBe("suspended");
    expect(row.suspendedAt).not.toBeNull();
    expect(fake.s.apps.get(project)!.revoked).toBe(true);
    expect(await routeRequest(`${slug}.creative.test`, "/sign-in", "creative.test", statusOf)).toEqual({ action: "not-found" });
    expect(await routeRequest(`${slug}.creative.test`, "/api/auth/sign-in/email", "creative.test", statusOf)).toEqual({ action: "not-found" });
    // Again: nothing revoked twice.
    await suspendOrg({ control, hub: fake.hub }, slug);
    await expect(approveOrg(await deps(), slug)).rejects.toMatchObject({ status: 409 });
  });

  it("makes a platform admin by command and signs them in with the password and a TOTP code, each code once", async () => {
    const { createPlatformAdmin, signInPlatform, platformAdminOf, signOutPlatform } = await import("@/lib/platform/admins");
    const made = await createPlatformAdmin(control, master, { email: "Ops@Platform.test", password: "a platform password" });
    const secret = new URL(made.otpauth).searchParams.get("secret")!;
    const [stored] = await control.select().from(controlSchema.platformAdmins).where(eq(controlSchema.platformAdmins.id, made.id));
    expect(stored!.email).toBe("ops@platform.test");
    expect(stored!.sealedTotpSecret).not.toContain(secret);

    let now = Date.parse("2026-12-01T10:00:00Z");
    const sd = { control, master, now: () => now };
    const code = () => totpAt(secret, stepOf(now));
    await expect(signInPlatform(sd, { email: "ops@platform.test", password: "a platform password", code: "000000" === code() ? "111111" : "000000" }, "10.0.0.1")).rejects.toMatchObject({ status: 401 });
    await expect(signInPlatform(sd, { email: "ops@platform.test", password: "wrong password!", code: code() }, "10.0.0.1")).rejects.toMatchObject({ status: 401 });
    await expect(signInPlatform(sd, { email: "nobody@platform.test", password: "a platform password", code: code() }, "10.0.0.1")).rejects.toMatchObject({ status: 401 });
    const session = await signInPlatform(sd, { email: "OPS@platform.test", password: "a platform password", code: code() }, "10.0.0.1");
    expect(await platformAdminOf(control, session.token, now)).toEqual({ id: made.id, email: "ops@platform.test" });
    // The same code, spent.
    await expect(signInPlatform(sd, { email: "ops@platform.test", password: "a platform password", code: code() }, "10.0.0.2")).rejects.toMatchObject({ status: 401 });
    expect(await platformAdminOf(control, session.token, session.expiresAt.getTime() + 1)).toBeNull();
    await signOutPlatform(control, session.token);
    expect(await platformAdminOf(control, session.token, now)).toBeNull();

    // Too many tries for one address.
    now += 60 * 60_000;
    for (let i = 0; i < 5; i++) await signInPlatform(sd, { email: "ops@platform.test", password: "x".repeat(12), code: "000000" }, `10.1.0.${i}`).catch(() => undefined);
    await expect(signInPlatform(sd, { email: "ops@platform.test", password: "a platform password", code: code() }, "10.1.0.9")).rejects.toMatchObject({ status: 429 });
  });
});
