import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Db } from "@/db/client";
import type { Actor } from "@/lib/access/store";
import { setHubProject, SpaceHubError, syncSpaceCrew } from "@/lib/spaces/hub-project";

// a8: an admin binds a space to a hub project from the UI. The app asks the hub (as the admin) whether the project
// exists and whether they may manage it, saves it, writes the audit log, and one button writes the crew to the hub.

const h = vi.hoisted(() => ({ audits: [] as { action: string; target: string; result: string }[], sets: [] as unknown[], row: null as null | Record<string, unknown> }));
vi.mock("@/lib/access/store", () => ({
  audit: async (_db: unknown, e: { action: string; target: string; result: string }) => {
    h.audits.push(e);
  },
}));
vi.mock("@/lib/crew/campaign", () => ({
  hubProfilesOfSpace: async () => [{ handle: "lumen-planner", name: "Planner", description: "d", instructions: "i", permissions: { tools: { mode: "allowlist", allow: [] } } }],
}));

const db = {
  select: () => ({ from: () => ({ where: async () => (h.row ? [h.row] : []) }) }),
  update: () => ({
    set: (v: unknown) => {
      h.sets.push(v);
      return { where: async () => undefined };
    },
  }),
} as unknown as Db;
const by = { login: "admin", name: "Admin" } as Actor;
const res = (status: number, body: unknown = {}) => new Response(JSON.stringify(body), { status });

beforeEach(() => {
  h.audits = [];
  h.sets = [];
  h.row = { id: "s1", slug: "lumen", name: "Lumen", hubProject: null };
});

/** The organization's own projects, the only ones a space may be bound to. */
const OWN = new Set(["lumen-retail", "nope", "theirs", "p"]);

describe("setHubProject", () => {
  it("saves the project when the hub shows it to the admin, and writes the audit log", async () => {
    const calls: string[] = [];
    const hub = async (p: string) => {
      calls.push(p);
      return res(200);
    };
    expect(await setHubProject(db, hub, by, "lumen", " lumen-retail ", OWN)).toEqual({ slug: "lumen", name: "Lumen", hubProject: "lumen-retail" });
    expect(calls).toEqual(["/v1/projects/lumen-retail/admin"]);
    expect(h.sets).toEqual([{ hubProject: "lumen-retail" }]);
    expect(h.audits).toEqual([expect.objectContaining({ action: "space.hub-project.set", target: "lumen", result: "ok" })]);
  });

  it("refuses a project the hub does not know (404) and one the admin may not manage (403), saving nothing", async () => {
    await expect(setHubProject(db, async () => res(404), by, "lumen", "nope", OWN)).rejects.toMatchObject({ status: 404 });
    await expect(setHubProject(db, async () => res(403), by, "lumen", "theirs", OWN)).rejects.toMatchObject({ status: 403 });
    await expect(setHubProject(db, async () => res(500), by, "lumen", "p", OWN)).rejects.toMatchObject({ status: 502 });
    await expect(setHubProject(db, async () => res(200), by, "lumen", "bad name!", OWN)).rejects.toMatchObject({ status: 400 });
    expect(h.sets).toEqual([]);
    expect(h.audits).toEqual([]);
  });

  it("refuses a project that is not the organization's own, even one the hub shows the admin, without calling the hub", async () => {
    const hub = vi.fn(async () => res(200));
    await expect(setHubProject(db, hub, by, "lumen", "another-orgs-project", OWN)).rejects.toMatchObject({ status: 403 });
    expect(hub).not.toHaveBeenCalled();
    expect(h.sets).toEqual([]);
  });

  it("keeps the space's current project allowed", async () => {
    h.row = { id: "s1", slug: "lumen", name: "Lumen", hubProject: "legacy" };
    expect((await setHubProject(db, async () => res(200), by, "lumen", "legacy", new Set<string>())).hubProject).toBe("legacy");
  });

  it("clears the binding with an empty name without calling the hub", async () => {
    const hub = vi.fn();
    h.row = { id: "s1", slug: "lumen", name: "Lumen", hubProject: "old" };
    expect((await setHubProject(db, hub, by, "lumen", "", OWN)).hubProject).toBeNull();
    expect(hub).not.toHaveBeenCalled();
    expect(h.audits[0]).toMatchObject({ action: "space.hub-project.clear" });
  });
});

describe("syncSpaceCrew", () => {
  it("creates the missing profiles on the space's project and logs it", async () => {
    h.row = { id: "s1", slug: "lumen", name: "Lumen", hubProject: "lumen-retail" };
    const calls: string[] = [];
    const hub = async (p: string, init?: RequestInit) => {
      calls.push(`${init?.method} ${p}`);
      return init?.method === "GET" ? res(404) : res(201);
    };
    expect(await syncSpaceCrew(db, hub, by, "lumen")).toEqual([{ handle: "lumen-planner", action: "created" }]);
    expect(calls).toEqual(["GET /v1/projects/lumen-retail/agents/lumen-planner", "POST /v1/projects/lumen-retail/agents"]);
    expect(h.audits[0]).toMatchObject({ action: "space.crew.sync", result: "ok" });
  });

  it("needs a bound space and reports a hub refusal as 403", async () => {
    await expect(syncSpaceCrew(db, async () => res(200), by, "lumen")).rejects.toBeInstanceOf(SpaceHubError);
    h.row = { id: "s1", slug: "lumen", name: "Lumen", hubProject: "lumen-retail" };
    await expect(syncSpaceCrew(db, async () => res(403), by, "lumen")).rejects.toMatchObject({ status: 403 });
    expect(h.audits.at(-1)).toMatchObject({ result: "bad" });
  });
});
