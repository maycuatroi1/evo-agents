import { describe, expect, it, vi } from "vitest";

// Readiness reports a missing setting as down, with 503, instead of failing with 500: the operator reads which part
// is missing from the probe names, and the container's liveness check keeps answering.
vi.mock("@/lib/config", () => ({
  config: () => {
    throw new Error("missing environment variable HUB_APP_SECRET");
  },
}));
vi.mock("@/db/client", () => ({
  db: () => {
    throw new Error("the database was reached without settings");
  },
}));

describe("the health route with a setting missing", () => {
  it("answers 503 with every probe down", async () => {
    const { GET } = await import("@/app/api/health/route");
    const res = await GET(new Request("https://app.test/api/health"));
    expect(res.status).toBe(503);
    expect(await res.json()).toEqual({ ok: false, configuration: false, database: false, hub: false, "media bucket": false, render: false });
  });

  it("still answers the liveness check", async () => {
    const { GET } = await import("@/app/api/health/route");
    const res = await GET(new Request("https://app.test/api/health?live"));
    expect(res.status).toBe(200);
  });
});
