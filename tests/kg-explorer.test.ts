import { EventType, type AGUIEvent } from "@ag-ui/core";
import { afterEach, describe, expect, it, vi } from "vitest";
import { translator } from "@/lib/i18n";
import { askRun, askStream } from "@/lib/kg/ask";
import { TtlCache, toolKey } from "@/lib/kg/cache";
import { KgToolError, forgetProject, kgClient, type KgNode } from "@/lib/kg/client";
import { answerText, explore, indexDeclared, type Declared, type GraphView } from "@/lib/kg/explore";
import { filterView, kindCounts, layout } from "@/lib/kg/layout";
import { SseReader, readSse } from "@/lib/kg/sse-read";
import { documentId, nodeId } from "@/lib/kg/kinds";
import type { HubCall } from "@/lib/dlp";

// The Graph screen reads the enterprise graph with the person's own hub session through the hub's kg tools; a
// kg_search can take about two seconds, so the BFF caches per login. These tests drive the explorer against a fake
// hub: no test calls a real hub.

const S1 = "11111111-1111-4111-8111-111111111111";
const S2 = "99999999-9999-4999-8999-999999999999";
const C1 = "22222222-2222-4222-8222-222222222222";
const spaces = [{ id: S1, slug: "northwind", name: "Northwind", chatId: 42 }];

const declared: Declared[] = [
  { slug: "space-northwind", kind: "BrandSpace", spaceId: S1, entityId: S1, links: {} },
  { slug: `campaign-${C1}`, kind: "Campaign", spaceId: S1, entityId: C1, links: { in_space: ["space-northwind"], uses: [`insight-${C1}`], created_by: ["member-linh"] } },
  { slug: `insight-${C1}`, kind: "Insight", spaceId: S1, entityId: C1, links: { in_space: ["space-northwind"], derived_from: [`research-${C1}`] } },
  { slug: `research-${C1}`, kind: "Research", spaceId: S1, entityId: C1, links: { in_space: ["space-northwind"] } },
  { slug: "member-linh", kind: "TeamMember", spaceId: null, entityId: "linh", links: { in_space: ["space-northwind"] } },
  // Another brand space the reader is not in: never drawn, never probed.
  { slug: "campaign-other", kind: "Campaign", spaceId: S2, entityId: "x", links: { uses: [`insight-${C1}`] } },
];
const index = indexDeclared(declared, spaces);

const CAMPAIGN = nodeId("Campaign", `campaign-${C1}`);
const INSIGHT = nodeId("Insight", `insight-${C1}`);
const RESEARCH = nodeId("Research", `research-${C1}`);
const SPACE = nodeId("BrandSpace", "space-northwind");
const MEMBER = nodeId("TeamMember", "member-linh");
const label = (level = "internal") => ({ level, audience: ["chat:42"] });

/** A fake hub's kg tools for a reader cleared for internal: the confidential research exists but reads as locked. */
function fakeKgHub(opts: { delayMs?: number; error?: string } = {}) {
  const seen: { path: string; args: Record<string, unknown> }[] = [];
  const visible: Record<string, KgNode> = {
    [CAMPAIGN]: { id: CAMPAIGN, kind: "Campaign", name: "Autumn travel card", label: label() },
    [INSIGHT]: { id: INSIGHT, kind: "Insight", name: "Fear of hidden fees", label: label() },
    [SPACE]: { id: SPACE, kind: "BrandSpace", name: "Northwind", label: label() },
    [MEMBER]: { id: MEMBER, kind: "TeamMember", name: "Linh", label: { level: "internal" } },
  };
  const hub = vi.fn(async (path: string, init: RequestInit) => {
    const args = (JSON.parse(String(init.body)) as { arguments: Record<string, unknown> }).arguments;
    seen.push({ path, args });
    if (opts.delayMs) await new Promise((r) => setTimeout(r, opts.delayMs));
    const tool = path.split("/").pop();
    if (opts.error) return Response.json({ isError: true, content: [{ type: "text", text: `error: ${opts.error}` }] });
    if (tool === "kg_search") {
      return Response.json({
        structuredContent: {
          results: [
            { id: `${documentId(`campaign-${C1}`)}#angle`, kind: "Section", name: "Angle", label: label() },
            { id: documentId(`campaign-${C1}`), kind: "Document", name: "Autumn travel card", label: label() },
            { id: "repo:src/app.ts", kind: "File", name: "app.ts" },
          ],
        },
      });
    }
    if (tool === "kg_context") {
      return Response.json({
        structuredContent: {
          seeds: args.ids,
          nodes: [visible[CAMPAIGN], visible[INSIGHT], visible[SPACE], { id: documentId(`campaign-${C1}`), kind: "Document", name: "Autumn travel card" }],
          edges: [
            { src: CAMPAIGN, rel: "uses", dst: INSIGHT },
            { src: documentId(`campaign-${C1}`), rel: "defines", dst: CAMPAIGN },
          ],
        },
      });
    }
    const id = String(args.id);
    if (id === RESEARCH) return Response.json({ structuredContent: { node: { id, kind: "Research", label: label("confidential"), locked: true }, out: [], in: [] } });
    if (visible[id]) return Response.json({ structuredContent: { node: visible[id], out: [], in: [] } });
    return Response.json({ isError: true, content: [{ type: "text", text: "error: no visible node has that id" }] });
  });
  return { hub, seen };
}

afterEach(() => {
  vi.useRealTimers();
});

describe("the BFF cache of kg answers", () => {
  it("answers a repeated slow search from the cache, and a call on its way only once", async () => {
    vi.useFakeTimers();
    const cache = new TtlCache<string>({ ttlMs: 60_000 });
    let loads = 0;
    const slow = () => new Promise<string>((r) => setTimeout(() => r(`answer ${++loads}`), 2000));
    const a = cache.through("k", slow);
    const b = cache.through("k", slow);
    await vi.advanceTimersByTimeAsync(2000);
    expect(await a).toEqual({ value: "answer 1", cached: false });
    expect(await b).toEqual({ value: "answer 1", cached: true });
    expect(await cache.through("k", slow)).toEqual({ value: "answer 1", cached: true });
    expect(loads).toBe(1);
  });

  it("forgets an answer after its time, and does not keep a failure", async () => {
    let t = 0;
    const cache = new TtlCache<string>({ ttlMs: 1000, now: () => t });
    await cache.through("k", async () => "old");
    t = 1001;
    expect(await cache.through("k", async () => "new")).toEqual({ value: "new", cached: false });
    await expect(cache.through("f", () => Promise.reject(new Error("down")))).rejects.toThrow("down");
    expect(await cache.through("f", async () => "up")).toEqual({ value: "up", cached: false });
  });

  it("evicts the least recently used past its size", async () => {
    const cache = new TtlCache<number>({ max: 2 });
    cache.set("a", 1);
    cache.set("b", 2);
    cache.get("a");
    cache.set("c", 3);
    expect(cache.get("b")).toBeUndefined();
    expect(cache.get("a")).toBe(1);
    expect(cache.size).toBe(2);
  });

  it("keys by login, so one reader's clearance never answers another", () => {
    const k = (login: string) => toolKey(login, "acme", "kg_search", { query: "q", limit: 12 });
    expect(k("Linh")).toBe(k("linh"));
    expect(k("linh")).not.toBe(k("an"));
    expect(toolKey("a", "p", "t", { b: 1, a: 2 })).toBe(toolKey("a", "p", "t", { a: 2, b: 1 }));
  });
});

describe("the kg tools client", () => {
  it("posts the tool's arguments to the project's route and reads structuredContent", async () => {
    const { hub, seen } = fakeKgHub();
    const client = kgClient({ hub, project: "acme-group", login: "linh", cache: new TtlCache() });
    const hits = await client.search("autumn");
    expect(seen[0]).toEqual({ path: "/v1/kg/acme-group/tools/kg_search", args: { query: "autumn", limit: 12 } });
    expect(hub.mock.calls[0]![1]).toMatchObject({ method: "POST" });
    expect(hits).toHaveLength(3);
    await client.search("autumn");
    expect(hub).toHaveBeenCalledTimes(1);
    expect(client.calls.map((c) => c.cached)).toEqual([false, true]);
  });

  it("turns a tool's isError into a KgToolError and a refused route into a HubError", async () => {
    const client = kgClient({ hub: fakeKgHub({ error: "no visible node has that id" }).hub, project: "p", login: "linh", cache: new TtlCache() });
    await expect(client.node("x")).rejects.toEqual(new KgToolError("kg_node", "no visible node has that id"));
    expect(client.calls[0]).toMatchObject({ tool: "kg_node", ok: false });
    const refused = kgClient({ hub: async () => new Response("{}", { status: 403 }), project: "p", login: "linh", cache: new TtlCache() });
    await expect(refused.search("q")).rejects.toMatchObject({ status: 403 });
  });

  it("goes over fetch to the hub with the reader's own token", async () => {
    const fetchMock = vi.fn(async () => Response.json({ structuredContent: { results: [] } }));
    vi.stubGlobal("fetch", fetchMock);
    try {
      const { hubFetch } = await import("@/lib/hub");
      const client = kgClient({ hub: (p, init) => hubFetch("https://hub.test", "reader-token", p, init), project: "p", login: "linh", cache: new TtlCache() });
      await client.search("q");
      const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
      expect(url).toBe("https://hub.test/v1/kg/p/tools/kg_search");
      expect(new Headers(init.headers).get("Authorization")).toBe("Bearer reader-token");
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("drops a project's answers after a sync, for every login", async () => {
    const cache = new TtlCache<unknown>();
    cache.set(toolKey("linh", "acme", "kg_search", {}), 1);
    cache.set(toolKey("an", "acme", "kg_node", {}), 2);
    cache.set(toolKey("an", "other", "kg_node", {}), 3);
    forgetProject("acme", cache);
    expect(cache.size).toBe(1);
  });
});

describe("the Graph agent's exploration", () => {
  const client = () => kgClient({ hub: fakeKgHub().hub, project: "acme", login: "linh", cache: new TtlCache() });

  it("seeds from the workspace's documents among the hits, not from sections or code", async () => {
    const view = await explore(client(), "autumn", index);
    expect(view.seeds).toEqual([CAMPAIGN]);
    expect(view.nodes.find((n) => n.id === CAMPAIGN)).toMatchObject({ name: "Autumn travel card", kind: "Campaign", space: "northwind", locked: false });
  });

  it("draws the neighbourhood and the declared links, without the document's defines edge", async () => {
    const view = await explore(client(), "autumn", index);
    const rels = view.edges.map((e) => `${e.src} ${e.rel} ${e.dst}`);
    expect(rels).toContain(`${CAMPAIGN} uses ${INSIGHT}`);
    expect(rels).toContain(`${CAMPAIGN} in_space ${SPACE}`);
    expect(rels).toContain(`${CAMPAIGN} created_by ${MEMBER}`);
    expect(view.edges.some((e) => e.rel === "defines")).toBe(false);
    expect(view.nodes.some((n) => n.id.includes("campaign-other"))).toBe(false);
  });

  it("shows a node above the reader's clearance as existing: locked, nameless, its edge dashed", async () => {
    const view = await explore(client(), "autumn", index);
    const research = view.nodes.find((n) => n.id === RESEARCH)!;
    expect(research).toMatchObject({ locked: true, name: "", kind: "Research", level: "confidential" });
    expect(view.edges.find((e) => e.dst === RESEARCH)).toMatchObject({ src: INSIGHT, rel: "derived_from", locked: true });
    expect(view.withheld).toBe(1);
  });

  it("cites the seed and its neighbours and highlights the path between them", async () => {
    const view = await explore(client(), "autumn", index);
    expect(view.cites[0]).toBe(CAMPAIGN);
    expect(view.cites).toContain(INSIGHT);
    expect(view.path.length).toBeGreaterThan(0);
    for (const id of view.path) {
      const e = view.edges.find((x) => x.id === id)!;
      expect(e.src === CAMPAIGN || e.dst === CAMPAIGN).toBe(true);
    }
  });

  it("opens the neighbourhood of a focused node without a search", async () => {
    const { hub, seen } = fakeKgHub();
    const view = await explore(kgClient({ hub, project: "acme", login: "linh", cache: new TtlCache() }), "", index, {}, INSIGHT);
    expect(view.seeds).toEqual([INSIGHT]);
    expect(seen.some((s) => s.path.endsWith("kg_search"))).toBe(false);
  });

  it("answers in words without saying more of a locked node than that it exists", async () => {
    const view = await explore(client(), "autumn", index);
    const t = translator("en");
    const text = answerText(view, t, new Map([["northwind", "Northwind"]]));
    expect(text).toContain("Autumn travel card");
    expect(text).toContain("Northwind");
    expect(text).toContain(t("graph.answer.locked", { count: 1 }));
    expect(answerText({ nodes: [], edges: [], seeds: [], cites: [], path: [], withheld: 0 }, t, new Map())).toBe(t("graph.answer.none"));
  });
});

describe("the Graph agent's run", () => {
  const input = (hub: HubCall = fakeKgHub().hub) => ({
    client: kgClient({ hub, project: "acme", login: "linh", cache: new TtlCache() }),
    index,
    question: "autumn",
    t: translator("en"),
    spaceNames: new Map([["northwind", "Northwind"]]),
    runId: "r1",
  });

  it("streams a tool call per kg call, the graph, then the answer", async () => {
    const events: AGUIEvent[] = [];
    const view = await askRun(input(), (e) => events.push(e));
    const types = events.map((e) => e.type);
    expect(types[0]).toBe(EventType.RUN_STARTED);
    expect(types.at(-1)).toBe(EventType.RUN_FINISHED);
    expect(types.slice(1, 5)).toEqual([EventType.TOOL_CALL_START, EventType.TOOL_CALL_ARGS, EventType.TOOL_CALL_END, EventType.TOOL_CALL_RESULT]);
    const snapshot = events.find((e) => e.type === EventType.STATE_SNAPSHOT) as { snapshot: { graph: GraphView } };
    expect(snapshot.snapshot.graph).toEqual(view);
    expect(types.indexOf(EventType.STATE_SNAPSHOT)).toBeLessThan(types.indexOf(EventType.TEXT_MESSAGE_START));
    const lines = events.filter((e) => e.type === EventType.TOOL_CALL_RESULT).map((e) => JSON.parse((e as { content: string }).content) as { tool: string });
    expect(lines.map((l) => l.tool).slice(0, 2)).toEqual(["kg.search", "kg.context"]);
    expect(events.some((e) => e.type === EventType.CUSTOM && (e as { value: { tool: string } }).value.tool === "access.filter")).toBe(true);
  });

  it("ends with RUN_ERROR when the hub refuses", async () => {
    const events: AGUIEvent[] = [];
    const out = await askRun(input(async () => new Response("{}", { status: 502 })), (e) => events.push(e));
    expect(out).toBeNull();
    expect(events.at(-1)!.type).toBe(EventType.RUN_ERROR);
  });

  it("tolerates a two-second search: the run waits, then streams in order over SSE", async () => {
    vi.useFakeTimers();
    const got: unknown[] = [];
    const done = readSse(askStream(input(fakeKgHub({ delayMs: 2000 }).hub)), (e) => got.push(e));
    await vi.advanceTimersByTimeAsync(20_000);
    await done;
    const types = got.map((e) => (e as { type: string }).type);
    expect(types[0]).toBe(EventType.RUN_STARTED);
    expect(types.at(-1)).toBe(EventType.RUN_FINISHED);
  });
});

describe("the canvas", () => {
  const view: GraphView = {
    nodes: [
      { id: "a", kind: "Campaign", name: "A", locked: false, space: "n", level: null },
      { id: "b", kind: "Insight", name: "B", locked: false, space: "n", level: null },
      { id: "c", kind: "Research", name: "", locked: true, space: "n", level: "confidential" },
      { id: "d", kind: "BrandSpace", name: "D", locked: false, space: "n", level: null },
    ],
    edges: [
      { id: "a|uses|b", src: "a", rel: "uses", dst: "b", locked: false },
      { id: "b|derived_from|c", src: "b", rel: "derived_from", dst: "c", locked: true },
    ],
    seeds: ["a"],
    cites: ["a", "b"],
    path: ["a|uses|b"],
    withheld: 1,
  };

  it("lays out the same view the same way, seeds at the centre", () => {
    const one = layout(view);
    expect([...layout(view)]).toEqual([...one]);
    expect(one.get("a")).toMatchObject({ x: 0, y: 0, ring: 0 });
    expect(one.get("b")!.ring).toBe(1);
    expect(one.get("c")!.ring).toBe(2);
  });

  it("filters by kind, dropping the edges of a hidden kind", () => {
    const shown = filterView(view, new Set(["Research"]));
    expect(shown.nodes.map((n) => n.id)).toEqual(["a", "b", "d"]);
    expect(shown.edges.map((e) => e.id)).toEqual(["a|uses|b"]);
    expect(kindCounts(view).get("Research")).toBe(1);
  });
});

describe("reading the SSE answer", () => {
  it("parses whole frames across chunks and skips what is not an event", () => {
    const sse = new SseReader();
    expect(sse.push('id: 1\ndata: {"type":"RUN')).toEqual([]);
    expect(sse.push('_STARTED"}\n\n: ping\n\ndata: nope\n\ndata: {"a":1}\r\n\r\n')).toEqual([{ type: "RUN_STARTED" }, { a: 1 }]);
  });
});

// Signed out, the Graph routes answer 401 before they read anything.
vi.mock("@/lib/session", () => ({ currentSession: async () => null }));
vi.mock("@/db/client", () => ({
  db: () => {
    throw new Error("the database was read before the session check");
  },
}));

describe("the Graph routes check the session first", () => {
  const post = () => new Request("https://app.test/x", { method: "POST", headers: { host: "app.test", origin: "https://app.test" }, body: "{}" });
  const ctx = (params: Record<string, string>) => ({ params: Promise.resolve(params) }) as never;

  it.each([
    ["graph/ask", () => import("@/app/api/graph/ask/route").then((m) => m.POST(post()))],
    ["graph/node", () => import("@/app/api/graph/node/route").then((m) => m.GET(new Request("https://app.test/api/graph/node?id=x")))],
    ["spaces/[slug]/graph/sync", () => import("@/app/api/spaces/[slug]/graph/sync/route").then((m) => m.POST(post(), ctx({ slug: "northwind" })))],
    ["spaces/[slug]/members/[login]", () => import("@/app/api/spaces/[slug]/members/[login]/route").then((m) => m.PUT(post(), ctx({ slug: "northwind", login: "linh" })))],
  ])("%s", async (_, call) => {
    expect((await call()).status).toBe(401);
  });
});
