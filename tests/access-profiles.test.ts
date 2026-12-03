import { randomUUID } from "node:crypto";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { eq } from "drizzle-orm";
import { drizzle } from "drizzle-orm/node-postgres";
import { migrate } from "drizzle-orm/node-postgres/migrator";
import { Pool } from "pg";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { ROLE_RANK } from "@/db/access";
import * as schema from "@/db/schema";
import {
  auditCsv,
  BUILTIN,
  effectiveSpaceRole,
  fromGroups,
  groupsOf,
  inherited,
  PERMISSIONS,
  resolve,
  SPACE_ROLES,
  type AuditRow,
  type GroupMapping,
  type Setting,
} from "@/lib/access/model";
import { profileOf } from "@/lib/sso";

// Access admin (a6): the workspace roles over the brand-space roles, the permission profiles at three levels, IdP
// groups to roles, deactivation with the move of a person's work, the audit log, and the server check on every route.
// The model and the route checks run everywhere; the store runs on a real PostgreSQL when TEST_DATABASE_URL names a
// server this test may create a scratch database on (postgresql://postgres:test@127.0.0.1:55432/postgres).

const h = vi.hoisted(() => ({
  pool: null as unknown as import("pg").Pool | null,
  session: null as null | { org: string; token: string; login: string; name?: string; admin: boolean; expiresAt: string },
  /** When set, the store's permission answers come from here instead of the database. */
  fake: null as null | { admin: boolean; allowed: boolean },
  audits: [] as { action: string; result: string; target: string }[],
}));

vi.mock("@/lib/session", () => ({ currentSession: async () => h.session }));
vi.mock("@/db/client", async () => {
  const { drizzle: d } = await import("drizzle-orm/node-postgres");
  const s = await import("@/db/schema");
  return { db: () => (h.pool ? d(h.pool, { schema: s }) : ({} as never)) };
});
vi.mock("@/lib/access/store", async (importOriginal) => {
  const real = await importOriginal<typeof import("@/lib/access/store")>();
  const actor = (login: string) => ({ id: null, login, name: login, role: "author" as const, status: "active" as const });
  return {
    ...real,
    isWorkspaceAdmin: async (...a: Parameters<typeof real.isWorkspaceAdmin>) => (h.fake ? h.fake.admin : real.isWorkspaceAdmin(...a)),
    actorOf: async (...a: Parameters<typeof real.actorOf>) => (h.fake ? actor(a[1]) : real.actorOf(...a)),
    can: async (...a: Parameters<typeof real.can>) =>
      h.fake ? { allowed: h.fake.allowed, source: "role" as const, actor: actor(a[1].login) } : real.can(...a),
    audit: async (...a: Parameters<typeof real.audit>) => {
      if (h.fake) {
        h.audits.push({ action: a[1].action, result: a[1].result, target: a[1].target });
        return;
      }
      return real.audit(...a);
    },
  };
});
vi.mock("@/lib/guard", () => ({
  guardSpaceRow: async () => ({ ok: true, session: h.session, role: "member", space: { id: "s1", slug: "northwind-retail", name: "Northwind Retail", hubProject: null } }),
  guardCampaign: async () => ({
    ok: true,
    session: h.session,
    role: "cmo",
    campaign: { id: "c1", title: "Spring card launch", spaceId: "s1" },
  }),
}));

const ctx = (params: Record<string, string>) => ({ params: Promise.resolve(params) }) as never;
const req = (method: string, body?: unknown, origin = "https://app.test") =>
  new Request("https://app.test/x", {
    method,
    headers: { host: "app.test", ...(method === "GET" ? {} : { origin }) },
    body: body === undefined ? undefined : JSON.stringify(body),
  });

describe("permission profiles resolve over three levels", () => {
  const who = { id: "m1", role: "author" as const, status: "active" as const };

  it("falls back to the built-in defaults of the role", () => {
    for (const p of PERMISSIONS) expect(resolve([], who, p)).toEqual({ allowed: BUILTIN.author[p], source: "builtin" });
    expect(BUILTIN.reader).toEqual({ connector: false, video: false, skill: false, rule: false, budget: false });
    expect(Object.values(BUILTIN.admin).every(Boolean)).toBe(true);
  });

  it("reads the person first, then the role, then the account default", () => {
    const settings: Setting[] = [
      { level: "account", subject: "", permission: "skill", allowed: true },
      { level: "role", subject: "author", permission: "skill", allowed: false },
      { level: "account", subject: "", permission: "budget", allowed: true },
      { level: "user", subject: "m1", permission: "video", allowed: false },
      { level: "user", subject: "m2", permission: "connector", allowed: false },
    ];
    expect(resolve(settings, who, "skill")).toEqual({ allowed: false, source: "role" });
    expect(resolve(settings, who, "budget")).toEqual({ allowed: true, source: "account" });
    expect(resolve(settings, who, "video")).toEqual({ allowed: false, source: "user" });
    expect(resolve(settings, who, "connector")).toEqual({ allowed: true, source: "builtin" });
    expect(resolve(settings, { ...who, role: "admin" }, "skill")).toEqual({ allowed: true, source: "account" });
  });

  it("lets a deactivated person do nothing, whatever a switch says", () => {
    const settings: Setting[] = [{ level: "user", subject: "m1", permission: "connector", allowed: true }];
    expect(resolve(settings, { ...who, status: "deactivated" }, "connector").allowed).toBe(false);
  });

  it("says what a level inherits, so a switch set back to it is cleared", () => {
    const settings: Setting[] = [
      { level: "account", subject: "", permission: "skill", allowed: true },
      { level: "role", subject: "author", permission: "skill", allowed: false },
    ];
    expect(inherited(settings, "role", "author", "author", "skill")).toBe(true);
    expect(inherited(settings, "user", "m1", "author", "skill")).toBe(false);
    expect(inherited(settings, "account", "", "author", "skill")).toBe(BUILTIN.author.skill);
  });
});

describe("IdP groups give roles", () => {
  const mappings: GroupMapping[] = [
    { claim: "lumen-creative", workspaceRole: "author", space: "northwind-retail", spaceRole: "member" },
    { claim: "lumen-creative-leads", workspaceRole: "admin", space: "northwind-retail", spaceRole: "creative_director" },
    { claim: "lumen-compliance", workspaceRole: "reader", space: "northwind-pay", spaceRole: "viewer" },
  ];

  it("reads the groups claim as a list or a comma string", () => {
    expect(groupsOf({ groups: ["a", " b ", "a", 3] })).toEqual(["a", "b"]);
    expect(groupsOf({ groups: "a, b,," })).toEqual(["a", "b"]);
    expect(groupsOf({})).toEqual([]);
    expect(profileOf({ email: "mai.hoang@lumenops.example", groups: ["lumen-creative"] })).toEqual({
      email: "mai.hoang@lumenops.example",
      groups: ["lumen-creative"],
    });
    expect(profileOf({ email: 4 })).toEqual({ groups: [] });
  });

  it("gives the widest role among a person's groups, in the workspace and in each space", () => {
    expect(fromGroups(["lumen-creative", "lumen-creative-leads", "lumen-compliance"], mappings)).toEqual({
      role: "admin",
      spaces: { "northwind-retail": "creative_director", "northwind-pay": "viewer" },
    });
    expect(fromGroups(["unknown"], mappings)).toEqual({ role: null, spaces: {} });
  });

  it("puts the workspace role on top of a brand-space role", () => {
    expect(effectiveSpaceRole("cmo", "reader", "active")).toBe("viewer");
    expect(effectiveSpaceRole("member", "author", "active")).toBe("member");
    expect(effectiveSpaceRole("member", "admin", "deactivated")).toBeNull();
    expect(effectiveSpaceRole(null, "admin", "active")).toBeNull();
  });

  it("ranks the space roles as the database does", () => {
    expect([...SPACE_ROLES]).toEqual(Object.entries(ROLE_RANK).sort((a, b) => a[1] - b[1]).map(([r]) => r));
  });
});

describe("the audit export", () => {
  const row = (over: Partial<AuditRow>): AuditRow => ({
    id: 1,
    at: "2026-11-27T09:42:00.000Z",
    actorLogin: "mai.hoang",
    actorName: "Mai Hoang",
    category: "access",
    action: "profile.change",
    target: "Role author: rule on",
    result: "ok",
    detail: {},
    ...over,
  });

  it("lists exactly the rows given, with quotes where a cell needs them", () => {
    const csv = auditCsv([row({}), row({ id: 2, target: 'Spring, "card"' })]);
    const lines = csv.trimEnd().split("\r\n");
    expect(lines).toHaveLength(3);
    expect(lines[0]).toBe("time,actor_login,actor,category,action,target,result");
    expect(lines[2]).toContain('"Spring, ""card"""');
  });

  it("never lets a cell run as a spreadsheet formula", () => {
    const csv = auditCsv([row({ actorName: "=HYPERLINK(1)", target: "+1", action: "@x" })]);
    expect(csv).toContain("'=HYPERLINK(1)");
    expect(csv).toContain("'+1");
    expect(csv).toContain("'@x");
  });
});

describe("every server route checks the permission", () => {
  const root = join(__dirname, "..", "src", "app", "api", "access");
  const files = (dir: string): string[] =>
    readdirSync(dir).flatMap((f) => (statSync(join(dir, f)).isDirectory() ? files(join(dir, f)) : f === "route.ts" ? [join(dir, f)] : []));

  it("guards each handler of the access routes with the workspace admin check first", () => {
    const routes = files(root);
    expect(routes.length).toBeGreaterThanOrEqual(8);
    for (const file of routes) {
      const src = readFileSync(file, "utf8");
      const handlers = [...src.matchAll(/export async function (GET|POST|PUT|PATCH|DELETE)\([^)]*\)[^{]*\{\n([^\n]*)/g)];
      expect(handlers.length, file).toBeGreaterThan(0);
      for (const m of handlers) expect(m[2]!.trim(), `${file} ${m[1]}`).toBe("const guard = await guardWorkspaceAdmin(req);");
    }
  });

  it.each([
    ["campaigns/[id]/dispatch", "connector"],
    ["spaces/[slug]/generate", "connector"],
    ["campaigns/[id]/video/chat", "connector"],
    ["campaigns/[id]/video/renders", "video"],
    ["campaigns/[id]/flow/run", "connector"],
    ["connectors/[id]/test", "connector"],
    ["spaces/[slug]/rules", "rule"],
    ["rules/[id]", "rule"],
  ])("%s refuses without the %s permission", (route, permission) => {
    const src = readFileSync(join(__dirname, "..", "src", "app", "api", route, "route.ts"), "utf8");
    expect(src).toMatch(new RegExp(`refuseWithout\\(guard\\.session, "${permission}"`));
  });

  it.each([
    ["auth/callback", "IDP"],
    ["spaces/[slug]/members/[login]", "{ login: guard.session.login"],
    ["access/groups", "guard.actor"],
    ["access/groups/[id]", "guard.actor"],
  ])("%s syncs the hub grants after the change", (route, by) => {
    const src = readFileSync(join(__dirname, "..", "src", "app", "api", route, "route.ts"), "utf8");
    expect(src).toContain(`syncAfter(${route === "auth/callback" ? "d" : "db()"}, ${by}`);
  });

  describe("with the store's answers faked", () => {
    beforeEach(() => {
      h.session = { org: "northwind", token: "t", login: "duc.bui", admin: false, expiresAt: "" };
      h.fake = { admin: false, allowed: false };
      h.audits = [];
    });
    afterAll(() => {
      h.fake = null;
      h.session = null;
    });

    it.each([
      ["users GET", () => import("@/app/api/access/users/route").then((m) => m.GET(req("GET")))],
      ["users POST", () => import("@/app/api/access/users/route").then((m) => m.POST(req("POST", {})))],
      ["invites GET", () => import("@/app/api/access/invites/route").then((m) => m.GET(req("GET")))],
      ["invites/[id] DELETE", () => import("@/app/api/access/invites/[id]/route").then((m) => m.DELETE(req("DELETE"), ctx({ id: randomUUID() })))],
      ["sso GET", () => import("@/app/api/access/sso/route").then((m) => m.GET(req("GET")))],
      ["sso PUT", () => import("@/app/api/access/sso/route").then((m) => m.PUT(req("PUT", {})))],
      ["sso test", () => import("@/app/api/access/sso/test/route").then((m) => m.POST(req("POST", {})))],
      ["users/[login] PATCH", () => import("@/app/api/access/users/[login]/route").then((m) => m.PATCH(req("PATCH", { role: "admin" }), ctx({ login: "duc.bui" })))],
      ["deactivate", () => import("@/app/api/access/users/[login]/deactivate/route").then((m) => m.POST(req("POST", {}), ctx({ login: "x" })))],
      ["reactivate", () => import("@/app/api/access/users/[login]/reactivate/route").then((m) => m.POST(req("POST", {}), ctx({ login: "x" })))],
      ["profiles GET", () => import("@/app/api/access/profiles/route").then((m) => m.GET(req("GET")))],
      ["profiles PUT", () => import("@/app/api/access/profiles/route").then((m) => m.PUT(req("PUT", {})))],
      ["groups GET", () => import("@/app/api/access/groups/route").then((m) => m.GET(req("GET")))],
      ["groups POST", () => import("@/app/api/access/groups/route").then((m) => m.POST(req("POST", {})))],
      ["groups/[id] DELETE", () => import("@/app/api/access/groups/[id]/route").then((m) => m.DELETE(req("DELETE"), ctx({ id: randomUUID() })))],
      ["sync", () => import("@/app/api/access/sync/route").then((m) => m.POST(req("POST")))],
      ["audit", () => import("@/app/api/access/audit/route").then((m) => m.GET(req("GET")))],
    ])("%s answers 403 to someone who is not an admin", async (_name, call) => {
      const res = await call();
      expect(res.status).toBe(403);
      expect(await res.json()).toEqual({ error: "admins only" });
    });

    it("refuses a cross-origin write before the admin check", async () => {
      h.fake = { admin: true, allowed: true };
      const { POST } = await import("@/app/api/access/users/route");
      const res = await POST(req("POST", { login: "x" }, "https://evil.example"));
      expect(res.status).toBe(403);
      expect(await res.json()).toEqual({ error: "cross-origin write refused" });
    });

    it("answers 401 signed out", async () => {
      h.session = null;
      const { GET } = await import("@/app/api/access/audit/route");
      expect((await GET(req("GET"))).status).toBe(401);
    });

    it("refuses a video export the profile turns off, and writes the refusal to the audit log", async () => {
      const { POST } = await import("@/app/api/campaigns/[id]/video/renders/route");
      const res = await POST(req("POST", {}), ctx({ id: "c1" }));
      expect(res.status).toBe(403);
      expect(await res.json()).toMatchObject({ permission: "video" });
      expect(h.audits).toEqual([{ action: "permission.video", result: "bad", target: "Spring card launch: export" }]);
    });

    it("refuses a new rule the profile turns off, before reading the request", async () => {
      const { POST } = await import("@/app/api/spaces/[slug]/rules/route");
      const res = await POST(req("POST", { text: "No red on the logo" }), ctx({ slug: "northwind-retail" }));
      expect(res.status).toBe(403);
      expect(await res.json()).toMatchObject({ permission: "rule" });
      expect(h.audits).toEqual([{ action: "permission.rule", result: "bad", target: "Northwind Retail: add a rule" }]);
    });

    it("lets the route on when the profile allows it", async () => {
      h.fake = { admin: false, allowed: true };
      const { refuseWithout } = await import("@/lib/access/guard");
      expect(await refuseWithout(h.session!, "connector", "x")).toBeNull();
      expect(h.audits).toEqual([]);
    });
  });
});

// The store on PostgreSQL.

const admin = process.env.TEST_DATABASE_URL;
const scratch = `cw_test_${randomUUID().replace(/-/g, "").slice(0, 12)}`;

describe.skipIf(!admin)("access store on PostgreSQL", () => {
  let adminPool: Pool;
  const db = () => drizzle(h.pool!, { schema });
  const ids: Record<string, string> = {};
  const store = () => import("@/lib/access/store");
  const by = { id: null, login: "mai.hoang", name: "Mai Hoang", role: "admin" as const, status: "active" as const };

  beforeAll(async () => {
    adminPool = new Pool({ connectionString: admin, max: 1 });
    await adminPool.query(`CREATE DATABASE ${scratch}`);
    const url = new URL(admin!);
    url.pathname = `/${scratch}`;
    h.pool = new Pool({ connectionString: url.toString(), max: 4 });
    // The scratch database is dropped WITH (FORCE) at the end: a connection still closing then ends with an error.
    h.pool.on("error", () => undefined);
    await migrate(drizzle(h.pool), { migrationsFolder: "drizzle" });
    const [retail] = await db().insert(schema.spaces).values({ slug: "northwind-retail", name: "Northwind Retail", hubProject: "lumen-retail" }).returning();
    const [pay] = await db().insert(schema.spaces).values({ slug: "northwind-pay", name: "Northwind Pay" }).returning();
    ids.retail = retail!.id;
    ids.pay = pay!.id;
    for (const [login, role] of [
      ["mai.hoang", "admin"],
      ["linh.tran", "author"],
      ["khoa.dang", "author"],
      ["thao.vo", "reader"],
    ] as const) {
      const [m] = await db().insert(schema.members).values({ hubLogin: login, displayName: login, workspaceRole: role }).returning();
      ids[login] = m!.id;
      await db().insert(schema.spaceMembers).values({ spaceId: ids.retail, memberId: m!.id, role: "member" });
    }
    // A fresh database takes every migration: give it the time the other PostgreSQL suites have when they run alongside.
  }, 120_000);

  afterAll(async () => {
    await h.pool?.end();
    h.pool = null;
    await adminPool.query(`DROP DATABASE IF EXISTS ${scratch} WITH (FORCE)`);
    await adminPool.end();
  }, 60_000);

  it("maps IdP groups to roles and spaces at sign-in, keeps a role set by hand, and takes back what a group gave", async () => {
    const { addMapping, signIn } = await store();
    await addMapping(db(), by, { claim: "lumen-creative", workspaceRole: "author", space: "northwind-pay", spaceRole: "member" });
    await addMapping(db(), by, { claim: "lumen-creative-leads", workspaceRole: "admin", space: "northwind-retail", spaceRole: "creative_director" });
    expect(await signIn(db(), { login: "ha.nguyen", name: "Hà Nguyen", email: "ha.nguyen@lumenops.example", groups: ["lumen-creative"] })).toEqual({ ok: true });
    const [ha] = await db().select().from(schema.members).where(eq(schema.members.hubLogin, "ha.nguyen"));
    expect(ha).toMatchObject({ workspaceRole: "author", source: "sso", email: "ha.nguyen@lumenops.example", ssoGroups: ["lumen-creative"] });
    const spacesOf = async (id: string) =>
      (await db().select().from(schema.spaceMembers).where(eq(schema.spaceMembers.memberId, id))).map((r) => [r.spaceId, r.role, r.viaSso]);
    expect(await spacesOf(ha!.id)).toEqual([[ids.pay, "member", true]]);

    // linh.tran was put in Retail by hand: a group's role there does not overwrite it.
    await signIn(db(), { login: "linh.tran", groups: ["lumen-creative-leads"] });
    const [linh] = await db().select().from(schema.members).where(eq(schema.members.hubLogin, "linh.tran"));
    expect(linh!.workspaceRole).toBe("admin");
    expect(await spacesOf(ids["linh.tran"]!)).toEqual([[ids.retail, "member", false]]);

    // Out of the group: the space the group gave goes.
    await signIn(db(), { login: "ha.nguyen", groups: [] });
    expect(await spacesOf(ha!.id)).toEqual([]);

    // Out of the admin group: the role falls back to the default, and the log says the IdP changed it.
    await signIn(db(), { login: "linh.tran", groups: [] });
    const [after] = await db().select().from(schema.members).where(eq(schema.members.hubLogin, "linh.tran"));
    expect(after!.workspaceRole).toBe("author");
    const { isWorkspaceAdmin } = await store();
    expect(await isWorkspaceAdmin(db(), { login: "linh.tran", admin: false })).toBe(false);
    const [logged] = await db().select().from(schema.auditLog).where(eq(schema.auditLog.target, "linh.tran: admin to author"));
    expect(logged).toMatchObject({ actorLogin: "idp", action: "user.role" });
  });

  it("keeps a role an admin set by hand at the next sign-in", async () => {
    const { setRole, signIn } = await store();
    await signIn(db(), { login: "minh.le", groups: ["lumen-creative-leads"] });
    await setRole(db(), by, "minh.le", "reader");
    await signIn(db(), { login: "minh.le", groups: ["lumen-creative-leads"] });
    const [minh] = await db().select().from(schema.members).where(eq(schema.members.hubLogin, "minh.le"));
    expect(minh).toMatchObject({ workspaceRole: "reader", source: "invite" });
  });

  it("applies a mapping added or removed at once to the members who signed in", async () => {
    const { addMapping, deleteMapping, listMappings, signIn } = await store();
    await signIn(db(), { login: "quan.pham", name: "Quân Pham", groups: ["lumen-design"] });
    const [before] = await db().select().from(schema.members).where(eq(schema.members.hubLogin, "quan.pham"));
    expect(before!.workspaceRole).toBe("author");
    await addMapping(db(), by, { claim: "lumen-design", workspaceRole: "admin", space: "northwind-pay", spaceRole: "team_lead" });
    const roleOf = async () => (await db().select().from(schema.members).where(eq(schema.members.hubLogin, "quan.pham")))[0]!.workspaceRole;
    const spaces = async () => (await db().select().from(schema.spaceMembers).where(eq(schema.spaceMembers.memberId, before!.id))).map((r) => [r.spaceId, r.role]);
    expect(await roleOf()).toBe("admin");
    expect(await spaces()).toEqual([[ids.pay, "team_lead"]]);
    // thao.vo never signed in: no groups known, so the mapping leaves the role alone.
    const [thao] = await db().select().from(schema.members).where(eq(schema.members.hubLogin, "thao.vo"));
    expect(thao!.workspaceRole).toBe("reader");

    const mapping = (await listMappings(db())).find((m) => m.claim === "lumen-design")!;
    await deleteMapping(db(), by, mapping.id);
    expect(await roleOf()).toBe("author");
    expect(await spaces()).toEqual([]);
  });

  it("turns an invitation into a member at the first sign-in", async () => {
    const { signIn } = await store();
    const { createInvite } = await import("@/lib/auth/invites");
    const org = { id: "org-northwind", dataKey: null, hubApp: "cw", name: "Northwind" };
    const mails: string[] = [];
    const deps = { sessionKey: "k", baseUrl: "https://northwind.creative.test", sendMail: async (m: { to: string }) => void mails.push(m.to) };
    await createInvite(db(), org, deps, by, { email: "Duc.Bui@agency.example", name: "Đức Bui", role: "reader" });
    expect(mails).toEqual(["duc.bui@agency.example"]);
    await expect(createInvite(db(), org, deps, by, { email: "duc.bui@agency.example", role: "reader" })).rejects.toMatchObject({ status: 409 });
    const [held] = await db().select().from(schema.members).where(eq(schema.members.email, "duc.bui@agency.example"));
    expect(held).toMatchObject({ status: "invited", source: "invite", workspaceRole: "reader", hubLogin: "duc-bui_cw" });
    await signIn(db(), { login: held!.hubLogin, groups: [] });
    const [duc] = await db().select().from(schema.members).where(eq(schema.members.id, held!.id));
    expect(duc).toMatchObject({ status: "active", source: "invite", workspaceRole: "reader", displayName: "Đức Bui" });
  });

  it("puts the workspace role on top of the space role in every space route", async () => {
    const { roleIn } = await import("@/db/access");
    expect(await roleIn(db(), "thao.vo", "northwind-retail")).toBe("viewer");
    expect(await roleIn(db(), "linh.tran", "northwind-retail")).toBe("member");
  });

  it("deactivates a person, moves their work to the heir, refuses their sign-in, and undoes it within 30 days", async () => {
    const { can, deactivate, isDeactivated, listUsers, reactivate, signIn } = await store();
    const khoa = ids["khoa.dang"]!;
    const [asset] = await db()
      .insert(schema.assets)
      .values({ spaceId: ids.retail!, objectKey: `k/${randomUUID()}`, name: "kv.png", contentType: "image/png", status: "ready", createdBy: khoa })
      .returning();
    const [campaign] = await db().insert(schema.campaigns).values({ spaceId: ids.retail!, title: "Spring", sop: "key-visual", createdBy: khoa }).returning();
    const [cut] = await db().insert(schema.videoCuts).values({ campaignId: campaign!.id, spaceId: ids.retail!, timeline: {}, createdBy: khoa }).returning();

    await expect(deactivate(db(), by, { login: "khoa.dang", heir: "thao.vo", keepName: true })).rejects.toMatchObject({ status: 409 });
    await expect(deactivate(db(), by, { login: "mai.hoang", heir: "linh.tran", keepName: true })).rejects.toMatchObject({ status: 409 });
    const moved = await deactivate(db(), by, { login: "khoa.dang", heir: "linh.tran", keepName: false });
    expect(moved).toEqual({ assets: [asset!.id], campaigns: [campaign!.id], cuts: [cut!.id] });
    const owner = async () => [
      (await db().select().from(schema.assets).where(eq(schema.assets.id, asset!.id)))[0]!.createdBy,
      (await db().select().from(schema.campaigns).where(eq(schema.campaigns.id, campaign!.id)))[0]!.createdBy,
      (await db().select().from(schema.videoCuts).where(eq(schema.videoCuts.id, cut!.id)))[0]!.createdBy,
    ];
    expect(await owner()).toEqual([ids["linh.tran"], ids["linh.tran"], ids["linh.tran"]]);
    expect(await isDeactivated(db(), "khoa.dang")).toBe(true);
    expect(await signIn(db(), { login: "khoa.dang", groups: ["lumen-creative-leads"] })).toEqual({ ok: false, reason: "deactivated" });
    expect((await can(db(), { login: "khoa.dang", admin: false }, "connector")).allowed).toBe(false);
    const { roleIn } = await import("@/db/access");
    expect(await roleIn(db(), "khoa.dang", "northwind-retail")).toBeNull();
    const view = (await listUsers(db())).find((u) => u.login === "khoa.dang")!;
    expect(view).toMatchObject({ name: "Former member", status: "deactivated", deactivation: { heir: "linh.tran", moved: 3 } });

    await expect(reactivate(db(), by, "khoa.dang", new Date(Date.now() + 31 * 86_400_000))).rejects.toMatchObject({ status: 409 });
    await reactivate(db(), by, "khoa.dang");
    expect(await owner()).toEqual([khoa, khoa, khoa]);
    const [back] = await db().select().from(schema.members).where(eq(schema.members.id, khoa));
    expect(back).toMatchObject({ status: "active", displayName: "khoa.dang" });
  });

  it("sets and clears profile switches, and the routes read them", async () => {
    const { can, setSetting } = await store();
    expect((await can(db(), { login: "linh.tran", admin: false }, "skill")).allowed).toBe(false);
    await setSetting(db(), by, { level: "role", subject: "author", permission: "skill", allowed: true }, "Role author");
    expect(await can(db(), { login: "linh.tran", admin: false }, "skill")).toMatchObject({ allowed: true, source: "role" });
    await setSetting(db(), by, { level: "user", subject: ids["linh.tran"]!, permission: "skill", allowed: false }, "linh.tran");
    expect(await can(db(), { login: "linh.tran", admin: false }, "skill")).toMatchObject({ allowed: false, source: "user" });
    await setSetting(db(), by, { level: "user", subject: ids["linh.tran"]!, permission: "skill", allowed: null }, "linh.tran");
    expect(await can(db(), { login: "linh.tran", admin: false }, "skill")).toMatchObject({ allowed: true, source: "role" });
    // A hub admin may do all of it; a reader nothing by default.
    expect((await can(db(), { login: "someone", admin: true }, "budget")).allowed).toBe(true);
    expect((await can(db(), { login: "thao.vo", admin: false }, "connector")).allowed).toBe(false);
  });

  it("serves the admin routes to a workspace admin and refuses an author", async () => {
    h.session = { org: "northwind", token: "t", login: "linh.tran", admin: false, expiresAt: "" };
    const users = await import("@/app/api/access/users/route");
    expect((await users.GET(req("GET"))).status).toBe(403);
    h.session = { org: "northwind", token: "t", login: "mai.hoang", admin: false, expiresAt: "" };
    const res = await users.GET(req("GET"));
    expect(res.status).toBe(200);
    const body = (await res.json()) as { users: { login: string }[] };
    expect(body.users.map((u) => u.login)).toContain("thao.vo");
    const role = await import("@/app/api/access/users/[login]/route");
    expect((await role.PATCH(req("PATCH", { role: "author" }), ctx({ login: "mai.hoang" }))).status).toBe(409);
    expect((await role.PATCH(req("PATCH", { role: "boss" }), ctx({ login: "thao.vo" }))).status).toBe(400);
  });

  it("keeps the audit log append-only, filters it and exports exactly the rows shown", async () => {
    const { listAudit } = await store();
    const all = await listAudit(db(), {});
    expect(all.map((r) => r.action)).toEqual(expect.arrayContaining(["group.map", "user.invite", "user.accept", "user.deactivate", "user.reactivate", "profile.change"]));
    expect((await listAudit(db(), { q: "Đức" })).every((r) => /Đức/.test(r.target + r.actorName))).toBe(true);
    await expect(h.pool!.query("UPDATE audit_log SET result = 'ok'")).rejects.toThrow(/cannot be edited or deleted/);
    await expect(h.pool!.query("DELETE FROM audit_log")).rejects.toThrow(/cannot be edited or deleted/);

    h.session = { org: "northwind", token: "t", login: "mai.hoang", admin: false, expiresAt: "" };
    const route = await import("@/app/api/access/audit/route");
    const shown = (await (await route.GET(new Request("https://app.test/x?category=access&q=khoa"))).json()) as { rows: AuditRow[] };
    const csv = await (await route.GET(new Request("https://app.test/x?category=access&q=khoa&format=csv"))).text();
    expect(csv.trimEnd().split("\r\n")).toHaveLength(shown.rows.length + 1);
    expect((await route.GET(new Request("https://app.test/x?category=nope"))).status).toBe(400);
    expect((await listAudit(db(), { category: "access" }))[0]!.action).toBe("audit.export");
  });
});
