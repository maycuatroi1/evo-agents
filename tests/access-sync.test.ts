import { describe, expect, it, vi } from "vitest";
import { summarize, syncProjects } from "@/lib/access/hub-sync";
import { HUB_ROLE, maxLevelFor, planGrants, type HubGrant, type SyncMember } from "@/lib/access/model";

// The members' grants on the hub projects follow their app roles (a6), written by the workspace's ops identity: the
// plan of changes, then the calls on a fake hub that speaks the routes of contracts/hub-seam.json.

const h = vi.hoisted(() => ({ ops: null as null | { hub: (p: string, i?: RequestInit) => Promise<Response>; login: string }, audits: [] as unknown[] }));
vi.mock("@/lib/kg/ops", () => ({ opsIdentity: async () => h.ops }));
vi.mock("@/lib/access/store", () => ({
  membersByProject: async () => ({ members: [{ login: "linh.tran", role: "author", status: "active" }], projects: new Map([["lumen-retail", new Set(["linh.tran"])]]) }),
  audit: async (_db: unknown, e: unknown) => {
    h.audits.push(e);
  },
}));

const LADDER = ["public", "internal", "confidential"];
const OPS = "lumen-ops";
const grant = (login: string, role: HubGrant["role"], max_level: string, granted_by: string | null = OPS): HubGrant => ({ login, role, max_level, granted_by });

describe("planGrants", () => {
  it("maps admin, author and reader to admin, writer and reader at the top or bottom of the ladder", () => {
    expect(HUB_ROLE).toEqual({ admin: "admin", author: "writer", reader: "reader" });
    expect(maxLevelFor("admin", LADDER)).toBe("confidential");
    expect(maxLevelFor("author", LADDER)).toBe("confidential");
    expect(maxLevelFor("reader", LADDER)).toBe("public");
    expect(() => maxLevelFor("reader", [])).toThrow(/ladder/);
  });

  it("grants a new member, keeps a grant that matches, and changes one the ops identity gave", () => {
    const members: SyncMember[] = [
      { login: "linh.tran", role: "author", status: "active" },
      { login: "mai.hoang", role: "admin", status: "active" },
      { login: "thao.vo", role: "reader", status: "active" },
    ];
    const grants = [grant("Mai.Hoang", "admin", "confidential"), grant("thao.vo", "writer", "confidential")];
    expect(planGrants(members, grants, LADDER, OPS)).toEqual([
      { kind: "put", login: "linh.tran", role: "writer", maxLevel: "confidential", from: null },
      { kind: "keep", login: "mai.hoang", reason: "same" },
      { kind: "put", login: "thao.vo", role: "reader", maxLevel: "public", from: "writer" },
    ]);
  });

  it("never raises, lowers or takes back a grant someone gave by hand", () => {
    const members: SyncMember[] = [
      { login: "minh.le", role: "reader", status: "active" },
      { login: "ha.nguyen", role: "admin", status: "active" },
      { login: "khoa.dang", role: "author", status: "deactivated" },
    ];
    const grants = [grant("minh.le", "admin", "confidential", "root"), grant("ha.nguyen", "writer", "confidential", "root"), grant("khoa.dang", "writer", "confidential", null)];
    expect(planGrants(members, grants, LADDER, OPS)).toEqual([
      { kind: "keep", login: "minh.le", reason: "not-ours" },
      { kind: "keep", login: "ha.nguyen", reason: "not-ours" },
      { kind: "keep", login: "khoa.dang", reason: "not-ours" },
    ]);
  });

  it("keeps the label of a hand grant: an author holding reader at public by hand is not lifted to writer at the top", () => {
    const members: SyncMember[] = [{ login: "linh.tran", role: "author", status: "active" }];
    const grants = [grant("linh.tran", "reader", "public", "root")];
    expect(planGrants(members, grants, LADDER, OPS)).toEqual([{ kind: "keep", login: "linh.tran", reason: "not-ours" }]);
  });

  it("takes back the grant it gave a deactivated person, gives none to an invitation, and leaves the ops identity and strangers alone", () => {
    const members: SyncMember[] = [
      { login: "khoa.dang", role: "author", status: "deactivated" },
      { login: "duc.bui", role: "reader", status: "invited" },
      { login: OPS, role: "admin", status: "active" },
    ];
    const grants = [grant("khoa.dang", "writer", "confidential"), grant(OPS, "admin", "confidential", "root"), grant("stranger", "reader", "public")];
    expect(planGrants(members, grants, LADDER, OPS)).toEqual([
      { kind: "delete", login: "khoa.dang", from: "writer" },
      { kind: "keep", login: OPS, reason: "ops" },
    ]);
  });
});

/** A hub with the grants of each project; `selfManaged` lists the projects whose admin route answers the ops identity. */
function fakeHub(projects: Record<string, HubGrant[]>, selfManaged: Set<string>) {
  const calls: string[] = [];
  const hub = async (path: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push(`${method} ${path}`);
    let m = /^\/v1\/projects\/([^/]+)\/admin$/.exec(path);
    if (m && method === "GET") {
      const p = decodeURIComponent(m[1]!);
      return projects[p] ? Response.json({ levels: LADDER, grants: projects[p] }) : new Response("{}", { status: 404 });
    }
    m = /^\/v1\/(?:projects\/([^/]+)\/admin\/grants|admin\/projects\/([^/]+)\/grants)\/([^/]+)$/.exec(path);
    if (m) {
      const p = decodeURIComponent((m[1] ?? m[2])!);
      if (m[1] && !selfManaged.has(p)) return new Response("{}", { status: 403 });
      const login = decodeURIComponent(m[3]!);
      const list = projects[p]!;
      const at = list.findIndex((g) => g.login === login);
      if (method === "DELETE") {
        if (at < 0) return new Response("{}", { status: 404 });
        list.splice(at, 1);
        return new Response(null, { status: 204 });
      }
      const body = JSON.parse(String(init!.body)) as { role: HubGrant["role"]; max_level: string };
      const next = grant(login, body.role, body.max_level);
      if (at < 0) list.push(next);
      else list[at] = next;
      return Response.json(next);
    }
    return new Response("{}", { status: 404 });
  };
  return { hub, calls };
}

describe("syncProjects", () => {
  const all: SyncMember[] = [
    { login: "linh.tran", role: "author", status: "active" },
    { login: "thao.vo", role: "reader", status: "active" },
    { login: "khoa.dang", role: "author", status: "deactivated" },
  ];

  it("writes each change on the project's admin route, and on the hub admin's when the project is not self-managed", async () => {
    const projects = { "lumen-retail": [grant("khoa.dang", "writer", "confidential")], "lumen-pay": [] as HubGrant[] };
    const { hub, calls } = fakeHub(projects, new Set(["lumen-retail"]));
    const out = await syncProjects(
      { hub, login: OPS },
      all,
      new Map([
        ["lumen-retail", new Set(["linh.tran", "thao.vo", "khoa.dang"])],
        ["lumen-pay", new Set(["thao.vo"])],
      ]),
    );
    expect(projects["lumen-retail"]).toEqual([grant("linh.tran", "writer", "confidential"), grant("thao.vo", "reader", "public")]);
    expect(projects["lumen-pay"]).toEqual([grant("thao.vo", "reader", "public")]);
    expect(calls).toContain("PUT /v1/projects/lumen-retail/admin/grants/linh.tran");
    expect(calls).toContain("DELETE /v1/projects/lumen-retail/admin/grants/khoa.dang");
    expect(calls).toContain("PUT /v1/projects/lumen-pay/admin/grants/thao.vo");
    expect(calls).toContain("PUT /v1/admin/projects/lumen-pay/grants/thao.vo");
    expect(out.every((r) => r.failed.length === 0 && !r.error)).toBe(true);
    expect(summarize(out)).toEqual({ target: "2 hub projects, 4 grant changes, 0 failed", changed: 4, failed: 0, result: "ok" });

    // Run again: nothing left to change.
    const again = await syncProjects({ hub, login: OPS }, all, new Map([["lumen-retail", new Set(["linh.tran", "thao.vo"])]]));
    expect(again[0]!.changes.every((c) => c.kind === "keep")).toBe(true);
  });

  it("takes back the grant of a member who left every space of the project", async () => {
    const projects = { "lumen-retail": [grant("linh.tran", "writer", "confidential")] };
    const { hub } = fakeHub(projects, new Set(["lumen-retail"]));
    await syncProjects({ hub, login: OPS }, all, new Map([["lumen-retail", new Set<string>()]]));
    expect(projects["lumen-retail"]).toEqual([]);
  });

  it("reports what the hub refused without stopping the other projects", async () => {
    const projects = { "lumen-retail": [] as HubGrant[] };
    const { hub } = fakeHub(projects, new Set());
    const refusing = async (path: string, init?: RequestInit) => (path.startsWith("/v1/admin/") ? new Response("{}", { status: 403 }) : hub(path, init));
    const out = await syncProjects(
      { hub: refusing, login: OPS },
      all,
      new Map([
        ["lumen-retail", new Set(["linh.tran"])],
        ["lumen-missing", new Set(["linh.tran"])],
      ]),
    );
    expect(out[0]!.failed).toEqual([{ login: "linh.tran", status: 403 }]);
    expect(out[1]!.error).toMatch(/lumen-missing \(404\)/);
    expect(summarize(out)).toMatchObject({ failed: 2, result: "warn" });
    expect(summarize([out[1]!])).toMatchObject({ result: "bad" });
  });
});

describe("syncHubGrants", () => {
  it("sends nothing without an ops identity", async () => {
    h.ops = null;
    h.audits = [];
    const { syncHubGrants } = await import("@/lib/access/run-sync");
    const by = { id: null, login: "mai.hoang", name: "Mai Hoang", role: "admin" as const, status: "active" as const };
    expect(await syncHubGrants({} as never, by)).toMatchObject({ result: "off" });
    expect(h.audits).toEqual([]);
  });

  it("syncs as the ops identity and writes the outcome to the audit log", async () => {
    const projects = { "lumen-retail": [] as HubGrant[] };
    const { hub, calls } = fakeHub(projects, new Set(["lumen-retail"]));
    h.ops = { hub, login: OPS };
    h.audits = [];
    const { syncHubGrants } = await import("@/lib/access/run-sync");
    const by = { id: null, login: "mai.hoang", name: "Mai Hoang", role: "admin" as const, status: "active" as const };
    expect(await syncHubGrants({} as never, by)).toMatchObject({ result: "ok", changed: 1 });
    expect(calls).toEqual(["GET /v1/projects/lumen-retail/admin", "PUT /v1/projects/lumen-retail/admin/grants/linh.tran"]);
    expect(h.audits).toEqual([expect.objectContaining({ action: "hub.sync", result: "ok", target: "1 hub projects, 1 grant changes, 0 failed" })]);
  });

  it("keeps out of the log a sign-in's sync that changed nothing, and logs one that did", async () => {
    const projects = { "lumen-retail": [grant("linh.tran", "writer", "confidential")] };
    const { hub } = fakeHub(projects, new Set(["lumen-retail"]));
    h.ops = { hub, login: OPS };
    h.audits = [];
    const { IDP, syncAfter } = await import("@/lib/access/run-sync");
    expect(await syncAfter({} as never, IDP, { quiet: true })).toMatchObject({ result: "ok", changed: 0 });
    expect(h.audits).toEqual([]);
    projects["lumen-retail"] = [];
    expect(await syncAfter({} as never, IDP, { quiet: true })).toMatchObject({ result: "ok", changed: 1 });
    expect(h.audits).toEqual([expect.objectContaining({ action: "hub.sync", actor: IDP })]);
  });
});
