import { describe, expect, it } from "vitest";
import { checkProxy } from "@/lib/bff";
import { loadConfig } from "@/lib/config";
import { sign, verify } from "@/lib/hmac";
import { EventBus } from "@/lib/events";
import { exchangeAppSession } from "@/lib/hub";
import { authSecret, orgSubkey } from "@/lib/auth/keys";
import { redirectTo } from "@/lib/session";
import { openSecret, sealSecret } from "@/lib/tenant/keys";
import { toIdentity } from "@/lib/sso";
import { streamPath } from "@/lib/stream";
import { receiveWebhook } from "@/lib/webhook";

const req = (method: string, headers: Record<string, string> = {}) =>
  new Request("https://app.test/api/hub/x", { method, headers: { host: "app.test", ...headers } });

describe("app-session exchange", () => {
  it("signs the body with the app secret and returns the hub session", async () => {
    let seen: { url: string; init: RequestInit } | undefined;
    const fetchStub = (async (url: string, init: RequestInit) => {
      seen = { url, init };
      return Response.json({ token: "eva_x", token_id: 1, login: "mai_app", admin: false, expires_at: "2030-01-01T00:00:00Z" });
    }) as unknown as typeof fetch;
    const out = await exchangeAppSession(
      { hubUrl: "https://hub.test", appName: "app", appSecret: "evk_secret", fetch: fetchStub, now: () => 1_700_000_000_000 },
      { subject: "s-1", login: "mai" },
    );
    expect(out.token).toBe("eva_x");
    expect(seen?.url).toBe("https://hub.test/v1/auth/app-session");
    const h = seen?.init.headers as Record<string, string>;
    expect(h["X-Evo-App-Timestamp"]).toBe("1700000000");
    expect(h["X-Evo-App-Signature"]).toBe(sign("evk_secret", "1700000000", seen?.init.body as string));
    expect(JSON.parse(seen?.init.body as string)).toEqual({ app: "app", subject: "s-1", login: "mai" });
  });

  it("raises the hub's refusal", async () => {
    const fetchStub = (async () => new Response("no", { status: 401 })) as unknown as typeof fetch;
    await expect(
      exchangeAppSession({ hubUrl: "https://h", appName: "a", appSecret: "s", fetch: fetchStub }, { subject: "s", login: "l" }),
    ).rejects.toMatchObject({ status: 401 });
  });

  it("makes a hub-safe login from the claims", () => {
    expect(toIdentity({ sub: "u1", email: "Mai.Tran@corp.example" })).toEqual({ subject: "u1", login: "Mai-Tran" });
    expect(() => toIdentity({})).toThrow();
    expect(toIdentity({ sub: "u2", preferred_username: "binh", name: " Nguyễn Anh Bình " })).toEqual({ subject: "u2", login: "binh", name: "Nguyễn Anh Bình" });
  });
});

describe("sign-in session", () => {
  const acme = { id: "org-acme", dataKey: Buffer.alloc(32, 1) };
  const globex = { id: "org-globex", dataKey: Buffer.alloc(32, 2) };
  it("signs each organization's sessions under a secret of its own", () => {
    expect(authSecret(acme, "k")).not.toBe(authSecret(globex, "k"));
    expect(authSecret(acme, "k")).toBe(authSecret(acme, "k"));
    // Before its key is made, an organization's secret still differs from every other's.
    expect(authSecret({ id: "a", dataKey: null }, "k")).not.toBe(authSecret({ id: "b", dataKey: null }, "k"));
  });
  it("keeps the hub token sealed server-side, readable for its own organization and session only", () => {
    const key = orgSubkey(acme, "k", "hub-session");
    const sealed = sealSecret(key, "hub-session:s1", "eva_t");
    expect(sealed).not.toContain("eva_t");
    expect(openSecret(key, "hub-session:s1", sealed)).toBe("eva_t");
    expect(() => openSecret(key, "hub-session:s2", sealed)).toThrow();
    expect(() => openSecret(orgSubkey(globex, "k", "hub-session"), "hub-session:s1", sealed)).toThrow();
  });
});

describe("same-origin proxy", () => {
  it("refuses the hub's own auth and admin routes", () => {
    expect(checkProxy(req("GET"), ["admin", "users"], "")).toMatchObject({ ok: false, status: 404 });
    expect(checkProxy(req("GET"), ["auth", "logout"], "")).toMatchObject({ ok: false, status: 404 });
  });
  it("refuses path tricks", () => {
    expect(checkProxy(req("GET"), ["chats", "..", "admin"], "")).toMatchObject({ ok: false, status: 400 });
  });
  it("refuses a slash, an encoded slash or a dot-segment hidden inside a segment", () => {
    for (const seg of ["1/../../admin", "1%2F..%2F..%2Fadmin", "%2e%2e", "a?b", "a#b", "a%5Cb", "%zz"]) {
      expect(checkProxy(req("GET"), ["chats", seg, "users"], "")).toMatchObject({ ok: false, status: 400 });
    }
  });
  it("passes a read, and a write only from the app's own origin", () => {
    expect(checkProxy(req("GET"), ["chats", "4", "messages"], "?after=2")).toEqual({
      ok: true,
      path: "/v1/chats/4/messages?after=2",
    });
    expect(checkProxy(req("POST"), ["projects", "p1", "task-runs"], "")).toMatchObject({ ok: false, status: 403 });
    expect(checkProxy(req("POST", { origin: "https://evil.test" }), ["projects", "p1", "task-runs"], "")).toMatchObject({ ok: false, status: 403 });
    expect(checkProxy(req("POST", { origin: "https://app.test" }), ["projects", "p1", "task-runs"], "")).toMatchObject({ ok: true });
  });
  it("passes a run's events and cancel, and reads a crew's agent profiles but never writes them", () => {
    expect(checkProxy(req("GET"), ["projects", "p1", "runs", "9", "events"], "?after=3")).toMatchObject({ ok: true, path: "/v1/projects/p1/runs/9/events?after=3" });
    expect(checkProxy(req("POST", { origin: "https://app.test" }), ["projects", "p1", "runs", "9", "cancel"], "")).toMatchObject({ ok: true });
    expect(checkProxy(req("GET"), ["projects", "p1", "agents", "lumen-lead"], "")).toMatchObject({ ok: true });
    expect(checkProxy(req("PATCH", { origin: "https://app.test" }), ["projects", "p1", "agents", "lumen-lead"], "")).toMatchObject({ ok: false, status: 405 });
    expect(checkProxy(req("POST", { origin: "https://app.test" }), ["projects", "p1", "agents"], "")).toMatchObject({ ok: false, status: 405 });
  });
});

describe("SSE paths", () => {
  it("maps a chat and a run, and nothing else", () => {
    expect(streamPath("chat", "12", null)).toBe("/v1/chats/12/stream");
    expect(streamPath("run", "7", "p1")).toBe("/v1/projects/p1/runs/7/stream");
    expect(streamPath("run", "7", null)).toBeNull();
    expect(streamPath("chat", "../x", null)).toBeNull();
    expect(streamPath("admin", "1", "p")).toBeNull();
  });
});

describe("hub webhook receiver", () => {
  const body = JSON.stringify({ id: "d1", event: "run.state", project: "p", created_at: "t", data: { state: "done" } });
  const now = 1_700_000_000;
  const make = (secret: string, ts = String(now)) =>
    new Request("https://app.test/api/webhooks/hub", {
      method: "POST",
      body,
      headers: { "x-evo-timestamp": ts, "x-evo-signature": sign(secret, ts, body) },
    });

  it("publishes a signed event once and flags the repeat", async () => {
    const bus = new EventBus();
    const got: string[] = [];
    bus.subscribe((e) => got.push(e.event));
    const deps = { secret: "evx", bus, now: () => now * 1000 };
    expect((await (await receiveWebhook(make("evx"), deps)).json()).duplicate).toBe(false);
    expect((await (await receiveWebhook(make("evx"), deps)).json()).duplicate).toBe(true);
    expect(got).toEqual(["run.state"]);
  });
  it("refuses a wrong secret and a stale timestamp", async () => {
    const deps = { secret: "evx", bus: new EventBus(), now: () => now * 1000 };
    expect((await receiveWebhook(make("nope"), deps)).status).toBe(401);
    expect((await receiveWebhook(make("evx", String(now - 4000)), deps)).status).toBe(401);
  });
  it("verify rejects a malformed timestamp", () => {
    expect(verify("s", "abc", "b", "sha256=00")).toBe(false);
  });
});

describe("config", () => {
  const base = {
    HUB_URL: "https://hub.test/",
    HUB_APP_SECRET: "s",
    SESSION_KEY: "k",
    HUB_WEBHOOK_SECRET: "w",
    WORKSPACE_ROOT_DOMAIN: "creative.test",
    CONTROL_DATABASE_URL: "postgres://x",
    S3_ACCESS_KEY_ID: "a",
    S3_SECRET_ACCESS_KEY: "s",
  };
  it("refuses the dev sign-in in production", () => {
    expect(() => loadConfig({ ...base, WORKSPACE_SSO: "dev", NODE_ENV: "production" })).toThrow(/NODE_ENV/);
    expect(() => loadConfig({ ...base, WORKSPACE_SSO: "dev" })).toThrow(/NODE_ENV/);
    expect(() => loadConfig({ ...base, WORKSPACE_SSO: "dev", NODE_ENV: "staging" })).toThrow(/NODE_ENV/);
    expect(loadConfig({ ...base, WORKSPACE_SSO: "dev", NODE_ENV: "development" }).hubUrl).toBe("https://hub.test");
    expect(loadConfig({ ...base, WORKSPACE_SSO: "dev", NODE_ENV: "test" }).sso).toBe("dev");
  });
  it("gives the dev stand-in a name and this app's admin screens, and nothing in oidc", () => {
    const dev = loadConfig({ ...base, WORKSPACE_SSO: "dev", NODE_ENV: "test", DEV_SSO_NAME: "Nguyễn Anh Bình", DEV_SSO_ADMIN: "1", DEV_SSO_GROUPS: "lumen-design, lumen-admins," });
    expect(dev.devUser).toEqual({ name: "Nguyễn Anh Bình", admin: true, groups: ["lumen-design", "lumen-admins"] });
    expect(loadConfig({ ...base, WORKSPACE_SSO: "dev", NODE_ENV: "test" }).devUser).toEqual({ name: undefined, admin: false, groups: [] });
    const oidc = { ...base, WORKSPACE_SSO: "oidc", OIDC_ISSUER: "https://sso.test", OIDC_CLIENT_ID: "c", OIDC_CLIENT_SECRET: "s", OIDC_REDIRECT_URI: "http://localhost/cb" };
    expect(loadConfig({ ...oidc, DEV_SSO_NAME: "X", DEV_SSO_ADMIN: "1" }).devUser).toEqual({ admin: false, groups: [] });
  });

  it("names the missing variable and never its value", () => {
    expect(() => loadConfig({ ...base, SESSION_KEY: "", WORKSPACE_SSO: "dev", NODE_ENV: "test" })).toThrow(/SESSION_KEY/);
  });
});

describe("sign-in redirects", () => {
  it("send the path as given, never resolved against the server's bind address", () => {
    const res = redirectTo("/");
    expect(res.status).toBe(307);
    expect(res.headers.get("location")).toBe("/");
    expect(redirectTo("https://idp.test/authorize?state=s").headers.get("location")).toBe("https://idp.test/authorize?state=s");
  });
});
