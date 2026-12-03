import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Org } from "@/lib/tenant/context";
import type { OrgStatus } from "@/lib/tenant/host";

// The organization a request or a piece of work runs for, and nothing reaching another's: the host decides the
// organization, an unknown or closed one is a 404 read from the control plane alone, a session and a write are good
// on their own organization's host only, and db() has no default database. No PostgreSQL: the control plane is a
// fake directory, Next's request scope a fake header store, and a pool is never connected.

const ROOT = "creative.test";

const org = (slug: string, status: OrgStatus = "active"): Org => ({
  id: `id-${slug}`,
  slug,
  name: slug.toUpperCase(),
  status,
  databaseUrl: `postgres://db.test/${slug}`,
  bucket: `media-${slug}`,
  hubApp: `cw-${slug}`,
  hubProject: null,
});

const h = vi.hoisted(() => ({
  orgs: new Map<string, Org>(),
  lookups: [] as string[],
  /** The control plane cannot be read. */
  down: false,
  /** The request being served, or null outside any request. */
  request: null as null | { headers: Headers; cookies: Map<string, string> },
}));

vi.mock("next/headers", () => ({
  headers: () => {
    if (!h.request) throw new Error("`headers` was called outside a request scope.");
    return Promise.resolve(h.request.headers);
  },
  cookies: () => {
    if (!h.request) throw new Error("`cookies` was called outside a request scope.");
    const jar = h.request.cookies;
    return Promise.resolve({ get: (name: string) => (jar.has(name) ? { name, value: jar.get(name)! } : undefined) });
  },
}));

vi.mock("@/lib/tenant/directory", async (importOriginal) => {
  const real = await importOriginal<typeof import("@/lib/tenant/directory")>();
  const fake = {
    async bySlug(slug: string) {
      if (h.down) throw new Error("control plane down");
      h.lookups.push(slug);
      return h.orgs.get(slug) ?? null;
    },
    async withStatus(statuses: readonly OrgStatus[]) {
      return [...h.orgs.values()].filter((o) => statuses.includes(o.status)).sort((a, b) => a.slug.localeCompare(b.slug));
    },
  };
  return { ...real, directory: async () => ({ ...fake, forget: () => undefined }) };
});

vi.mock("@/lib/config", async (importOriginal) => {
  const real = await importOriginal<typeof import("@/lib/config")>();
  return { ...real, config: () => ({ sessionKey: "session-key", rootDomain: ROOT }) };
});

beforeEach(() => {
  h.orgs = new Map(["acme", "globex"].map((s) => [s, org(s)]));
  h.orgs.set("initech", org("initech", "suspended"));
  h.orgs.set("umbrella", org("umbrella", "pending_verification"));
  h.orgs.set("hooli", org("hooli", "pending_approval"));
  h.lookups = [];
  h.down = false;
  h.request = null;
  process.env.WORKSPACE_ROOT_DOMAIN = ROOT;
});

afterEach(async () => {
  vi.restoreAllMocks();
  const { orgPools } = await import("@/db/pools");
  await orgPools().close();
});

/** A request as the middleware leaves it for the routes: the organization's slug in ORG_HEADER. */
async function inRequest(host: string) {
  const { ORG_HEADER, classifyHost } = await import("@/lib/tenant/host");
  const headers = new Headers({ host });
  const at = classifyHost(host, ROOT);
  if (at.kind === "org") headers.set(ORG_HEADER, at.slug);
  h.request = { headers, cookies: new Map() };
  return h.request;
}

describe("the host names the organization", () => {
  it("tells the root domain, an organization's subdomain and any other host apart", async () => {
    const { classifyHost } = await import("@/lib/tenant/host");
    expect(classifyHost("creative.test", ROOT)).toEqual({ kind: "root" });
    expect(classifyHost("Acme.Creative.Test:3000", ROOT)).toEqual({ kind: "org", slug: "acme" });
    expect(classifyHost("a.b.creative.test", ROOT)).toEqual({ kind: "none" });
    expect(classifyHost("acme.creative.test.evil.example", ROOT)).toEqual({ kind: "none" });
    expect(classifyHost("evilcreative.test", ROOT)).toEqual({ kind: "none" });
    expect(classifyHost("127.0.0.1:3000", ROOT)).toEqual({ kind: "none" });
  });

  it("reads the root domain from the environment, as a host name", async () => {
    const { rootDomainOf } = await import("@/lib/config");
    expect(rootDomainOf("https://Creative.Test:443/")).toBe("creative.test");
    expect(() => rootDomainOf("")).toThrow(/WORKSPACE_ROOT_DOMAIN/);
    expect(() => rootDomainOf("not a host")).toThrow(/WORKSPACE_ROOT_DOMAIN/);
  });

  it("serves an organization waiting for approval or active, and 404s an unknown, unverified or suspended one", async () => {
    const { routeRequest } = await import("@/lib/tenant/host");
    const statusOf = vi.fn(async (slug: string) => h.orgs.get(slug)?.status ?? null);
    expect(await routeRequest("acme.creative.test", "/", ROOT, statusOf)).toEqual({ action: "org", slug: "acme" });
    expect(await routeRequest("hooli.creative.test", "/library", ROOT, statusOf)).toEqual({ action: "org", slug: "hooli" });
    for (const slug of ["nobody", "initech", "umbrella"]) {
      expect(await routeRequest(`${slug}.creative.test`, "/", ROOT, statusOf)).toEqual({ action: "not-found" });
    }
    expect(statusOf.mock.calls.map((c) => c[0])).toEqual(["acme", "hooli", "nobody", "initech", "umbrella"]);
  });

  it("keeps the root domain to sign-up, the organization-name entry and the platform console", async () => {
    const { routeRequest } = await import("@/lib/tenant/host");
    const statusOf = vi.fn(async () => "active" as const);
    expect(await routeRequest("creative.test", "/", ROOT, statusOf)).toEqual({ action: "platform", rewrite: "/start" });
    for (const path of ["/start", "/signup", "/platform", "/platform/orgs", "/api/platform/orgs", "/api/health", "/_next/data/x.json"]) {
      expect(await routeRequest("creative.test", path, ROOT, statusOf)).toEqual({ action: "platform" });
    }
    for (const path of ["/library", "/api/auth/login", "/api/spaces/x", "/startx"]) {
      expect(await routeRequest("creative.test", path, ROOT, statusOf)).toEqual({ action: "not-found" });
    }
    for (const path of ["/start", "/signup", "/platform", "/api/platform/orgs"]) {
      expect(await routeRequest("acme.creative.test", path, ROOT, statusOf)).toEqual({ action: "not-found" });
    }
    expect(statusOf).not.toHaveBeenCalled();
  });

  it("answers the health check and the render callback on the internal address, and nothing else", async () => {
    const { routeRequest } = await import("@/lib/tenant/host");
    const statusOf = vi.fn(async () => "active" as const);
    expect(await routeRequest("127.0.0.1:3000", "/api/health", ROOT, statusOf)).toEqual({ action: "platform" });
    expect(await routeRequest("app:3000", "/api/render/callback", ROOT, statusOf)).toEqual({ action: "platform" });
    expect(await routeRequest("127.0.0.1:3000", "/library", ROOT, statusOf)).toEqual({ action: "not-found" });
    expect(statusOf).not.toHaveBeenCalled();
  });

  it("sends a person on the root domain to their organization's subdomain", async () => {
    const { workspaceUrl } = await import("@/lib/tenant/host");
    expect(workspaceUrl("acme", ROOT, "creative.test", "https")).toBe("https://acme.creative.test/");
    expect(workspaceUrl("acme", "localhost", "localhost:3000", "http")).toBe("http://acme.localhost:3000/");
  });
});

describe("the middleware", () => {
  const call = async (url: string, headers: Record<string, string> = {}) => {
    const { middleware } = await import("@/middleware");
    const u = new URL(url);
    return middleware(new NextRequest(url, { headers: { host: u.host, ...headers } }));
  };

  it("hands the organization's slug to the routes and drops one the client forged", async () => {
    const res = await call("https://acme.creative.test/library", { "x-cw-org": "globex" });
    expect(res.status).toBe(200);
    expect(res.headers.get("x-middleware-request-x-cw-org")).toBe("acme");
    const root = await call("https://creative.test/start", { "x-cw-org": "globex" });
    expect(root.status).toBe(200);
    expect(root.headers.get("x-middleware-request-x-cw-org")).toBeNull();
  });

  it("404s an unknown or suspended organization from the control plane alone", async () => {
    const { orgPools } = await import("@/db/pools");
    const opened = vi.spyOn(orgPools(), "get");
    expect((await call("https://nobody.creative.test/")).status).toBe(404);
    expect((await call("https://initech.creative.test/api/spaces")).status).toBe(404);
    expect(h.lookups).toEqual(["nobody", "initech"]);
    expect(opened).not.toHaveBeenCalled();
  });

  it("refuses to place a request without a root domain or a control plane", async () => {
    delete process.env.WORKSPACE_ROOT_DOMAIN;
    expect((await call("https://acme.creative.test/")).status).toBe(503);
    process.env.WORKSPACE_ROOT_DOMAIN = ROOT;
    h.down = true;
    expect((await call("https://acme.creative.test/")).status).toBe(503);
  });
});

describe("the database of the organization the code runs for", () => {
  it("refuses db() outside any organization, with no default database", async () => {
    const { db } = await import("@/db/client");
    const { NoOrgContextError } = await import("@/lib/tenant/context");
    expect(() => db()).toThrow(NoOrgContextError);
  });

  it("refuses a query on the root domain, where the request has no organization", async () => {
    await inRequest("creative.test");
    const { db } = await import("@/db/client");
    const { NoOrgContextError } = await import("@/lib/tenant/context");
    // drizzle wraps the refusal as the cause of its "Failed query" error.
    const refused = await db()
      .execute("select 1")
      .then(() => null, (e: unknown) => e);
    expect((refused as Error | null)?.cause).toBeInstanceOf(NoOrgContextError);
  });

  it("opens one small pool per organization, keyed by its slug, and closes it once idle", async () => {
    const { OrgPools } = await import("@/db/pools");
    let t = 0;
    const made: { url: string; max: number; ended: boolean }[] = [];
    const pools = new OrgPools(
      (url, o) => {
        const p = { url, max: o.max, ended: false, totalCount: 0, idleCount: 0, waitingCount: 0, end: async () => void (p.ended = true) };
        made.push(p);
        return p;
      },
      { max: 3, idleConnectionMs: 10_000, idlePoolMs: 300_000 },
      () => t,
    );
    const a = pools.get(org("acme"));
    expect(pools.get(org("acme"))).toBe(a);
    const g = pools.get(org("globex"));
    expect(made.map((m) => [m.url, m.max])).toEqual([
      ["postgres://db.test/acme", 3],
      ["postgres://db.test/globex", 3],
    ]);
    t = 200_000;
    pools.get(org("globex"));
    t = 400_000;
    expect(await pools.sweep()).toEqual(["acme"]);
    expect(a.ended).toBe(true);
    expect(g.ended).toBe(false);
    expect(pools.open()).toEqual(["globex"]);
    // A pool still lending a connection stays open, however long since it was last asked for.
    (g as { totalCount: number }).totalCount = 1;
    t = 2_000_000;
    expect(await pools.sweep()).toEqual([]);
  });

  it("keeps the pools small: three connections unless ORG_POOL_MAX says otherwise, never above twenty", async () => {
    const { poolOptions } = await import("@/db/pools");
    expect(poolOptions({}).max).toBe(3);
    expect(poolOptions({ ORG_POOL_MAX: "5" }).max).toBe(5);
    expect(poolOptions({ ORG_POOL_MAX: "500" }).max).toBe(3);
    expect(poolOptions({}).idleConnectionMs).toBeLessThanOrEqual(10_000);
  });

  it("reaches the entered organization's database, and the request's on its subdomain", async () => {
    const { db } = await import("@/db/client");
    const { orgPools } = await import("@/db/pools");
    const { runInOrg } = await import("@/lib/tenant/context");
    const pools = orgPools();
    const asked: string[] = [];
    vi.spyOn(pools, "get").mockImplementation((o) => {
      asked.push(o.slug);
      return { query: async () => ({ rows: [], fields: [], command: "SELECT", rowCount: 0 }) } as never;
    });
    await runInOrg(org("acme"), () => db().execute("select 1"));
    await inRequest("globex.creative.test");
    await db().execute("select 1");
    expect(asked).toEqual(["acme", "globex"]);
  });
});

describe("a session is its organization's", () => {
  // A Better Auth session cookie as an organization's instance signs it: the token, a dot, and the HMAC-SHA256 of the
  // token under the organization's own secret.
  const signed = async (slug: string, token: string) => {
    const { createHmac } = await import("node:crypto");
    const { authSecret } = await import("@/lib/auth/keys");
    const sig = createHmac("sha256", authSecret(org(slug), "session-key")).update(token).digest("base64");
    return `cw.session_token=${encodeURIComponent(`${token}.${sig}`)}`;
  };
  const spyQueries = async () => {
    const { orgPools } = await import("@/db/pools");
    const asked: string[] = [];
    vi.spyOn(orgPools(), "get").mockImplementation((o) => {
      return { query: async () => (asked.push(o.slug), { rows: [], fields: [], command: "SELECT", rowCount: 0 }) } as never;
    });
    return asked;
  };

  it("derives a secret of each organization's own", async () => {
    const { authSecret } = await import("@/lib/auth/keys");
    expect(authSecret(org("acme"), "k")).toBe(authSecret(org("acme"), "k"));
    expect(authSecret(org("acme"), "k")).not.toBe(authSecret(org("globex"), "k"));
    expect(authSecret({ ...org("acme"), dataKey: Buffer.alloc(32, 1) }, "k")).not.toBe(authSecret({ ...org("acme"), dataKey: Buffer.alloc(32, 2) }, "k"));
  });

  it("refuses organization A's cookie on organization B's host before reading any database", async () => {
    const asked = await spyQueries();
    const { currentSession } = await import("@/lib/session");
    const cookie = await signed("acme", "tok-a");
    (await inRequest("globex.creative.test")).headers.set("cookie", cookie);
    expect(await currentSession()).toBeNull();
    expect(asked).toEqual([]);
    // On A's own host the signature holds and A's database is asked for the session (which this fake does not have).
    (await inRequest("acme.creative.test")).headers.set("cookie", cookie);
    expect(await currentSession()).toBeNull();
    expect(new Set(asked)).toEqual(new Set(["acme"]));
  });

  it("has no signed-in person on the root domain", async () => {
    const asked = await spyQueries();
    const { currentSession } = await import("@/lib/session");
    (await inRequest("creative.test")).headers.set("cookie", await signed("acme", "tok-a"));
    expect(await currentSession()).toBeNull();
    expect(asked).toEqual([]);
  });

  it("sets the cookie for the host alone, with no Domain", async () => {
    const { getCookies } = await import("better-auth/cookies");
    const { authFor } = await import("@/lib/auth/instance");
    const auth = authFor(org("acme"));
    const cookies = getCookies(auth.options);
    expect(cookies.sessionToken.name).toBe("cw.session_token");
    expect((cookies.sessionToken.attributes as { domain?: string }).domain).toBeUndefined();
    expect((auth.options.advanced as { crossSubDomainCookies?: unknown } | undefined)?.crossSubDomainCookies).toBeUndefined();
    expect(auth.options.baseURL).toBe("http://acme.creative.test");
  });
});

describe("a write comes from the organization's own subdomain", () => {
  const write = (host: string, origin: string | null, slug?: string) => {
    const headers = new Headers({ host });
    if (origin) headers.set("origin", origin);
    if (slug) headers.set("x-cw-org", slug);
    return new Request(`https://${host}/api/spaces`, { method: "POST", headers });
  };

  it("takes the organization's own origin and refuses another's", async () => {
    const { sameOrigin } = await import("@/lib/same-origin");
    expect(sameOrigin(write("acme.creative.test", "https://acme.creative.test", "acme"))).toBe(true);
    expect(sameOrigin(write("acme.creative.test", "https://globex.creative.test", "acme"))).toBe(false);
    expect(sameOrigin(write("acme.creative.test", "https://creative.test", "acme"))).toBe(false);
    expect(sameOrigin(write("acme.creative.test", null, "acme"))).toBe(false);
    // A host that is not the organization's subdomain, even with a matching origin.
    expect(sameOrigin(write("globex.creative.test", "https://globex.creative.test", "acme"))).toBe(false);
  });

  it("refuses an organization's write when the root domain is not configured", async () => {
    delete process.env.WORKSPACE_ROOT_DOMAIN;
    const { sameOrigin } = await import("@/lib/same-origin");
    expect(sameOrigin(write("acme.creative.test", "https://acme.creative.test", "acme"))).toBe(false);
  });
});

describe("background work runs organization by organization", () => {
  it("enters each organization in turn, and one's failure does not stop the others", async () => {
    const { eachOrgOf } = await import("@/lib/tenant/each");
    const { enteredOrg } = await import("@/lib/tenant/context");
    const log = vi.fn();
    const seen: string[] = [];
    const each = eachOrgOf(async () => [org("acme"), org("globex"), org("hooli")], log);
    await each(async (o) => {
      seen.push(`${o.slug}:${enteredOrg()?.slug}`);
      await Promise.resolve();
      if (o.slug === "globex") throw new Error("boom");
    });
    expect(seen).toEqual(["acme:acme", "globex:globex", "hooli:hooli"]);
    expect(log).toHaveBeenCalledWith("globex: boom");
    expect(enteredOrg()).toBeUndefined();
  });

  it("goes over the organizations a subdomain serves, and no other", async () => {
    const { eachServedOrg } = await import("@/lib/tenant/each");
    const seen: string[] = [];
    await eachServedOrg()(async (o) => void seen.push(o.slug));
    expect(seen).toEqual(["acme", "globex", "hooli"]);
  });

  it("runs a worker's database work in the organization's own database", async () => {
    const { db } = await import("@/db/client");
    const { orgPools } = await import("@/db/pools");
    const { eachOrgOf } = await import("@/lib/tenant/each");
    const asked: string[] = [];
    vi.spyOn(orgPools(), "get").mockImplementation((o) => {
      asked.push(o.databaseUrl);
      return { query: async () => ({ rows: [], fields: [], command: "SELECT", rowCount: 0 }) } as never;
    });
    await eachOrgOf(async () => [org("acme"), org("globex")])(() => db().execute("select 1"));
    expect(asked).toEqual(["postgres://db.test/acme", "postgres://db.test/globex"]);
  });
});

describe("a render job names its organization", () => {
  const job = "0f8fad5b-d9cb-469f-a165-70867728950e";

  it("reads the organization and the job from the render service's id", async () => {
    const { parseSpecId } = await import("@/lib/render/jobs");
    expect(parseSpecId(`acme--${job}`)).toEqual({ org: "acme", jobId: job });
    expect(parseSpecId(job)).toEqual({ org: null, jobId: job });
    expect(parseSpecId("acme--not-a-job")).toBeNull();
  });

  it("prefixes the job's id with the organization it runs for", async () => {
    const { renderSpecId } = await import("@/lib/render/jobs");
    const { runInOrg } = await import("@/lib/tenant/context");
    expect(await runInOrg(org("acme"), () => renderSpecId(job))).toBe(`acme--${job}`);
  });

  it("never applies another organization's report", async () => {
    const { applyReport } = await import("@/lib/render/jobs");
    const { runInOrg } = await import("@/lib/tenant/context");
    const untouchable = new Proxy({}, { get: () => { throw new Error("the database was reached"); } }) as never;
    const report = { id: `globex--${job}`, status: "running" as const, progress: 10, error: null, bytes: null };
    expect(await runInOrg(org("acme"), () => applyReport(untouchable, report))).toEqual({ changed: false });
  });
});
