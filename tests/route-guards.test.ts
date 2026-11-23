import { beforeEach, describe, expect, it, vi } from "vitest";

// Signed out, a route answers 401 before it reads anything: no id of an asset, upload or campaign is probeable.
const reads = vi.hoisted(() => ({ count: 0 }));
vi.mock("@/lib/session", () => ({ currentSession: async () => null }));
vi.mock("@/db/client", () => ({
  db: () => {
    reads.count += 1;
    throw new Error("the database was read before the session check");
  },
}));

const id = "00000000-0000-4000-8000-000000000000";
const ctx = (params: Record<string, string>) => ({ params: Promise.resolve(params) }) as never;
const post = () => new Request("https://app.test/x", { method: "POST", headers: { host: "app.test", origin: "https://app.test" }, body: "{}" });
const get = () => new Request("https://app.test/x", { headers: { host: "app.test" } });

describe("routes check the session first", () => {
  beforeEach(() => {
    reads.count = 0;
  });

  it.each([
    ["dam/uploads/[id]/parts", () => import("@/app/api/dam/uploads/[id]/parts/route").then((m) => m.POST(post(), ctx({ id })))],
    ["dam/uploads/[id]/complete", () => import("@/app/api/dam/uploads/[id]/complete/route").then((m) => m.POST(post(), ctx({ id })))],
    ["dam/uploads/[id]/abort", () => import("@/app/api/dam/uploads/[id]/abort/route").then((m) => m.POST(post(), ctx({ id })))],
    ["dam/assets/[id]/url", () => import("@/app/api/dam/assets/[id]/url/route").then((m) => m.GET(get(), ctx({ id })))],
    ["campaigns/[id]", () => import("@/app/api/campaigns/[id]/route").then((m) => m.GET(get(), ctx({ id })))],
    ["campaigns/[id]/steps/[step]", () => import("@/app/api/campaigns/[id]/steps/[step]/route").then((m) => m.PUT(post(), ctx({ id, step: "execute" })))],
    ["campaigns/[id]/dispatch", () => import("@/app/api/campaigns/[id]/dispatch/route").then((m) => m.POST(post(), ctx({ id })))],
    ["campaigns/[id]/versions", () => import("@/app/api/campaigns/[id]/versions/route").then((m) => m.POST(post(), ctx({ id })))],
    ["campaigns/[id]/versions/undo", () => import("@/app/api/campaigns/[id]/versions/undo/route").then((m) => m.POST(post(), ctx({ id })))],
    ["versions/[id]/pins", () => import("@/app/api/versions/[id]/pins/route").then((m) => m.POST(post(), ctx({ id })))],
  ])("%s answers 401 without reading the database", async (_name, call) => {
    const res = await call();
    expect(res.status).toBe(401);
    expect(reads.count).toBe(0);
  });
});
