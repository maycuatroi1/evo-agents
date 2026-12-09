import { readFileSync } from "node:fs";
import { describe, expect, it, vi } from "vitest";
import { createSpaceChat, ensureAudienceChat, opsLogin, reconcileMembers, setChatMember, type Ops } from "@/lib/kg/audience";
import { memberDoc, spaceDocs, type SpaceData } from "@/lib/kg/creative";
import { syncDoc, syncDocs } from "@/lib/kg/sync";
import { KINDS, RELATIONS, SLUG, declaredLinks, docHash, nodeId, renderDoc, slugOf, type CreativeDoc } from "@/lib/kg/typed";
import { hubFetch } from "@/lib/hub";

// The workspace writes campaigns, artifacts, insights, audiences, brain rules, approvals, people and agents into the
// enterprise's hub project as typed documents (evo-agents docs/kg.md, "Typed documents"); every document of a brand
// space names the space's group chat as its audience, and that chat's people follow the space's members. These
// tests read the documents as the hub's typed.py would and drive the docs and chat routes against a fake hub: no
// test calls a real hub.

// typed.py: FRONT = r"\A\ufeff?---[ \t]*\r?\n(.*?)^---[ \t]*(?:\r?\n|\Z)" with re.S | re.M.
const FRONT = /^\uFEFF?---[ \t]*\r?\n([\s\S]*?)^---[ \t]*(?:\r?\n|$)/m;
const CHAT = /^chat:[1-9][0-9]*$/;

// evo_agents/kg/schema.py HUB_KINDS: a document whose type is one of them is refused.
const HUB_KINDS = [
  "Source", "Document", "Section", "File", "Directory", "Repo", "Symbol", "Commit", "PullRequest", "Plan", "PlanStep",
  "Seam", "Requirement", "UseCase", "Ticket", "Person", "Chat", "ChatThread", "ChatMessage", "Claim", "SignalKey",
  "Problem", "Goal", "Opportunity",
];
const HUB_RELATIONS = [
  "in_source", "child_of", "part_of", "declares", "owned_by", "consumed_by", "defined_in", "has_step", "depends_on",
  "in_repo", "touches", "defines", "member_of", "imports", "calls", "inherits", "overrides", "mentions", "implements",
  "verifies", "schedules", "changes", "merged_as", "measured_by", "addresses", "evidences", "answers", "refers_to",
  "implemented_by", "synonym_of", "merged_from",
];

/** The block of a rendered document as a small YAML reader sees it: scalars, flow lists and one nested mapping. */
function front(body: string): { data: Record<string, unknown>; text: string } {
  const m = FRONT.exec(body);
  if (!m || m.index !== 0) throw new Error("no front matter at the top");
  const data: Record<string, unknown> = {};
  let nested: Record<string, unknown> | null = null;
  const value = (raw: string): unknown => {
    raw = raw.trim();
    if (raw.startsWith("[")) return raw.slice(1, -1).split(",").map((s) => value(s));
    if (raw.startsWith('"')) return JSON.parse(raw);
    return raw;
  };
  for (const line of m[1]!.split("\n")) {
    if (!line.trim()) continue;
    const kv = /^(\s*)([a-z_]+):\s*(.*)$/.exec(line);
    if (!kv) throw new Error(`unreadable line ${line}`);
    if (kv[1]) nested![kv[2]!] = value(kv[3]!);
    else if (kv[3] === "") data[kv[2]!] = nested = {};
    else {
      data[kv[2]!] = value(kv[3]!);
      nested = null;
    }
  }
  return { data, text: body.slice(m[0].length) };
}

const SPACE = { id: "11111111-1111-4111-8111-111111111111", slug: "northwind", name: "Northwind", chatId: 42 };
const C1 = "22222222-2222-4222-8222-222222222222";
const C2 = "33333333-3333-4333-8333-333333333333";

function data(over: Partial<SpaceData> = {}): SpaceData {
  return {
    space: SPACE,
    campaigns: [
      {
        id: C1,
        title: "Autumn travel card",
        sop: "full",
        status: "review",
        createdBy: "linh",
        steps: [
          { step: "context", payload: { notes: "Launch before October.\nAudience: Young travellers 22-30" } },
          { step: "research", payload: { notes: "Survey of 800 card holders: 61% fear hidden fees abroad." } },
          { step: "empathy", payload: { notes: "Fear of hidden fees when paying abroad." } },
          { step: "angle", payload: { notes: "B", scores: { clarity: 5, relevance: 5, distinct: 4, brand: 5, feasible: 4, emotion: 5, proof: 4 } } },
        ],
      },
      { id: C2, title: "Business account", sop: "quick", status: "draft", createdBy: "an", steps: [{ step: "context", payload: { audience: "Young travellers 22-30" } }] },
    ],
    versions: [
      { id: "44444444-4444-4444-8444-444444444444", campaignId: C1, version: 3, format: "kv", note: "Angle B", createdBy: "linh", reverted: false },
      { id: "55555555-5555-4555-8555-555555555555", campaignId: C1, version: 2, format: "kv", note: null, createdBy: "linh", reverted: true },
    ],
    approvals: [{ id: "66666666-6666-4666-8666-666666666666", campaignId: C1, round: 1, tier: "cmo", decision: "approved", actor: "minh" }],
    bannedTerms: [{ term: "free forever", reason: "misleading" }],
    standards: [{ code: "logo-min", label: "Logo at least 24 px" }],
    ...over,
  };
}

const bySlug = (docs: CreativeDoc[]) => new Map(docs.map((d) => [d.slug, d]));

describe("the typed documents' format", () => {
  it("opens with the block typed.py reads, then the title and the text", () => {
    const doc = spaceDocs(data()).find((d) => d.kind === "Campaign" && d.entityId === C1)!;
    const body = renderDoc(doc);
    const { data: block, text } = front(body);
    expect(block.type).toBe("Campaign");
    expect(block.level).toBe("internal");
    expect(block.audience).toBe("chat:42");
    expect(block.links).toEqual({
      created_by: "member-linh",
      in_space: "space-northwind",
      targets: "audience-northwind-young-travellers-22-30",
      uses: [`brief-${C1}`, `insight-${C1}`],
    });
    expect(text.startsWith("\n# Autumn travel card\n")).toBe(true);
    expect(text).toContain("SOP: full. Status: review.");
  });

  it("writes several targets of one relation as a sorted flow list", () => {
    const rule = spaceDocs(data()).find((d) => d.kind === "BrainRule" && d.title.startsWith("Banned"))!;
    expect(front(renderDoc(rule)).data.links).toEqual({ enforced_by: ["agent-northwind-brand", "agent-northwind-compliance"], in_space: "space-northwind" });
  });

  it("refuses an audience that is not a chat, which would keep the document out of the graph", () => {
    const doc = { ...memberDoc({ login: "linh", displayName: "Linh", spaces: ["northwind"] }), audience: ["team:design"] };
    expect(() => renderDoc(doc)).toThrow(/chat:<id>/);
  });

  it("quotes a scalar YAML would read otherwise, and keeps slugs to the hub's pattern", () => {
    for (const d of spaceDocs(data())) {
      expect(d.slug).toMatch(SLUG);
      for (const { slug } of declaredLinks(d.links)) expect(slug).toMatch(SLUG);
    }
    const long = slugOf("audience", "x".repeat(80), "y".repeat(80));
    expect(long.length).toBeLessThanOrEqual(100);
    expect(long).toMatch(SLUG);
    expect(slugOf("audience", "Khách hàng trẻ, Đà Nẵng")).toBe("audience-khach-hang-tre-da-nang");
  });

  it("names typed nodes as the hub's build does", () => {
    expect(nodeId("BrainRule", "rule-northwind-logo-min")).toBe("plugin.docs:brainrule:rule-northwind-logo-min");
  });

  it("hashes what it renders: the same document, the same hash", () => {
    const [a] = spaceDocs(data());
    expect(docHash(a!)).toBe(docHash({ ...a! }));
    expect(docHash(a!)).not.toBe(docHash({ ...a!, title: "Renamed" }));
  });
});

describe("what a brand space writes", () => {
  it("writes every kind the brief names, with the space's chat as audience", () => {
    const docs = spaceDocs(data());
    const kinds = new Set(docs.map((d) => d.kind));
    for (const k of ["BrandSpace", "Campaign", "Artifact", "Insight", "Audience", "BrainRule", "Approval", "Agent", "Research"]) {
      expect(kinds.has(k as never)).toBe(true);
    }
    for (const d of docs) {
      expect(d.audience).toEqual(["chat:42"]);
      expect(d.audience.every((a) => CHAT.test(a))).toBe(true);
      expect(d.spaceId).toBe(SPACE.id);
    }
  });

  it("writes nothing for a space without a hub chat: fail closed", () => {
    expect(spaceDocs(data({ space: { ...SPACE, chatId: null } }))).toEqual([]);
  });

  it("links the documents to each other by slug", () => {
    const docs = bySlug(spaceDocs(data()));
    expect(docs.get(`insight-${C1}`)!.links).toEqual({ in_space: ["space-northwind"], derived_from: [`research-${C1}`] });
    expect(docs.get("artifact-44444444-4444-4444-8444-444444444444")!.links).toEqual({ artifact_of: [`campaign-${C1}`], made_by: ["member-linh"], built_on: [`angle-${C1}`] });
    expect(docs.get("approval-66666666-6666-4666-8666-666666666666")!.links).toEqual({ approves: [`campaign-${C1}`], signed_by: ["member-minh"] });
    // A link names only documents the sync writes (or a team member, written with the space's members).
    for (const d of docs.values()) {
      for (const { slug } of declaredLinks(d.links)) expect(docs.has(slug) || slug.startsWith("member-")).toBe(true);
    }
  });

  it("keeps one audience node for two campaigns that name it, and skips a reverted version", () => {
    const docs = spaceDocs(data());
    expect(docs.filter((d) => d.kind === "Audience")).toHaveLength(1);
    expect(docs.filter((d) => d.kind === "Artifact")).toHaveLength(1);
    expect(bySlug(docs).get(`campaign-${C2}`)!.links.targets).toEqual(["audience-northwind-young-travellers-22-30"]);
  });

  it("labels research confidential, a level off the ladder, so it reads as the highest and shows locked", () => {
    const research = spaceDocs(data()).find((d) => d.kind === "Research")!;
    expect(research.level).toBe("confidential");
    expect(front(renderDoc(research)).data.level).toBe("confidential");
    // The docs routes check only the stored label: the survey itself stays in the workspace.
    expect(renderDoc(research)).not.toContain("61%");
    const open = data();
    open.campaigns[0]!.steps[1]!.payload.confidential = false;
    expect(spaceDocs(open).find((d) => d.kind === "Research")!.level).toBe("internal");
  });

  it("writes a team member for the whole enterprise, linked to their spaces", () => {
    const m = memberDoc({ login: "linh", displayName: "Linh Tran", spaces: ["northwind", "lumen"] });
    expect(m).toMatchObject({ kind: "TeamMember", slug: "member-linh", audience: [], spaceId: null, links: { in_space: ["space-northwind", "space-lumen"] } });
    expect(front(renderDoc(m)).data).not.toHaveProperty("audience");
  });
});

describe("the ontology the enterprise project needs", () => {
  const yaml = readFileSync("contracts/kg-ontology.yaml", "utf8");
  const kinds = [...yaml.split("relations:")[0]!.matchAll(/^\s+-\s+([A-Za-z]+)\s*$/gm)].map((m) => m[1]);
  const relations = [...yaml.matchAll(/\{name:\s*([a-z_]+),\s*domain:\s*\[([^\]]*)\],\s*range:\s*\[([^\]]*)\]\}/g)];

  it("adds every kind and relation the documents use, none of them the hub's own", () => {
    expect(kinds.sort()).toEqual([...KINDS].sort());
    expect(relations.map((m) => m[1]).sort()).toEqual([...RELATIONS].sort());
    for (const k of KINDS) expect(HUB_KINDS.map((h) => h.toLowerCase())).not.toContain(k.toLowerCase());
    for (const r of RELATIONS) expect(HUB_RELATIONS.includes(r)).toBe(false);
  });

  it("gives each link a domain and range its documents keep", () => {
    const rule = new Map(relations.map((m) => [m[1]!, { domain: m[2]!.split(",").map((s) => s.trim()), range: m[3]!.split(",").map((s) => s.trim()) }]));
    const docs = [...spaceDocs(data()), memberDoc({ login: "linh", displayName: "Linh", spaces: ["northwind"] })];
    const kindOf = new Map(docs.map((d) => [d.slug, d.kind]));
    kindOf.set("member-an", "TeamMember");
    kindOf.set("member-minh", "TeamMember");
    for (const d of docs) {
      for (const { rel, slug } of declaredLinks(d.links)) {
        expect(rule.get(rel)!.domain, `${d.kind} ${rel}`).toContain(d.kind);
        expect(rule.get(rel)!.range, `${rel} ${slug}`).toContain(kindOf.get(slug));
      }
    }
  });
});

/** A fake hub's docs route: documents by slug with their versions, a 409 on a stale base_version. */
function fakeDocsHub(opts: { refuse?: number; moved?: Record<string, number> } = {}) {
  const versions = new Map<string, number>(Object.entries(opts.moved ?? {}));
  const calls: { method: string; path: string; body?: Record<string, unknown> }[] = [];
  const hub = vi.fn(async (path: string, init: RequestInit) => {
    const method = init.method ?? "GET";
    const body = init.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : undefined;
    calls.push({ method, path, body });
    if (opts.refuse) return new Response("{}", { status: opts.refuse });
    const slug = path.split("/").pop()!;
    const latest = versions.get(slug) ?? 0;
    if (method === "GET") return latest ? Response.json({ latest_version: latest, shown: { body: "" } }) : new Response("{}", { status: 404 });
    if (body!.base_version !== latest) return new Response("{}", { status: 409 });
    versions.set(slug, latest + 1);
    return Response.json({ document: slug, version: latest + 1, created: latest === 0, changed: true });
  });
  return { hub, calls, versions };
}

describe("writing to the docs route", () => {
  const doc = spaceDocs(data()).find((d) => d.kind === "Campaign")!;

  it("creates a new document with base_version 0 and the rendered block", async () => {
    const { hub, calls } = fakeDocsHub();
    const out = await syncDoc(hub, "northwind-group", doc, undefined);
    expect(out).toMatchObject({ action: "written", version: 1, created: true });
    expect(calls).toHaveLength(1);
    expect(calls[0]).toMatchObject({ method: "PUT", path: `/v1/x/docs/northwind-group/documents/${doc.slug}` });
    expect(calls[0]!.body).toMatchObject({ title: doc.title, body: renderDoc(doc), format: "markdown", base_version: 0 });
  });

  it("does not write a document whose rendering did not change", async () => {
    const { hub } = fakeDocsHub();
    const out = await syncDoc(hub, "p", doc, { hash: docHash(doc), version: 4 });
    expect(out).toEqual({ slug: doc.slug, action: "unchanged", version: 4, hash: docHash(doc) });
    expect(hub).not.toHaveBeenCalled();
  });

  it("saves a changed document as the next version of the one it knows", async () => {
    const { hub, calls } = fakeDocsHub({ moved: { [doc.slug]: 4 } });
    const out = await syncDoc(hub, "p", doc, { hash: "old", version: 4 });
    expect(out).toMatchObject({ action: "written", version: 5 });
    expect(calls.map((c) => c.body?.base_version)).toEqual([4]);
  });

  it("on a 409 reads the latest version and writes once more: the workspace is the source", async () => {
    const { hub, calls } = fakeDocsHub({ moved: { [doc.slug]: 7 } });
    const out = await syncDoc(hub, "p", doc, { hash: "old", version: 4 });
    expect(out).toMatchObject({ action: "written", version: 8 });
    expect(calls.map((c) => `${c.method} ${c.body?.base_version ?? ""}`)).toEqual(["PUT 4", "GET ", "PUT 7"]);
  });

  it("stops at a refused docs route and says why, writing nothing more", async () => {
    const docs = spaceDocs(data());
    const { hub } = fakeDocsHub({ refuse: 403 });
    const seen: string[] = [];
    const result = await syncDocs(hub, "p", docs, new Map(), (d) => void seen.push(d.slug));
    expect(result).toMatchObject({ status: "unavailable", code: 403, route: "PUT /v1/x/docs/{project}/documents/{slug}" });
    expect(hub).toHaveBeenCalledTimes(1);
    expect(seen).toEqual([]);
  });

  it("writes them all in turn and reports each", async () => {
    const docs = spaceDocs(data());
    const { hub } = fakeDocsHub();
    const seen: string[] = [];
    const result = await syncDocs(hub, "p", docs, new Map(), (d) => void seen.push(d.slug));
    expect(result.status).toBe("done");
    expect(seen).toEqual(docs.map((d) => d.slug));
    expect(result.outcomes.every((o) => o.action === "written")).toBe(true);
  });

  it("calls the hub with the session token over fetch", async () => {
    const fetchMock = vi.fn(async () => Response.json({ document: "x", version: 1, created: true, changed: true }));
    vi.stubGlobal("fetch", fetchMock);
    try {
      await syncDoc((p, init) => hubFetch("https://hub.test", "tok", p, init), "p", doc, undefined);
      const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
      expect(url).toBe(`https://hub.test/v1/x/docs/p/documents/${doc.slug}`);
      expect(new Headers(init.headers).get("Authorization")).toBe("Bearer tok");
    } finally {
      vi.unstubAllGlobals();
    }
  });
});

/** A fake hub's chat routes, as the hub keeps them (chat_members.py::remove_person): chats with their creator and
 * people, the caller named by `as`, and only a chat's creator taking someone else out (403 otherwise). */
function fakeChatHub(people: string[], creator = "ops", refuse: Record<string, number> = {}) {
  const chats = new Map<number, { creator: string; people: Set<string> }>([[42, { creator, people: new Set([creator, ...people]) }]]);
  let next = 43;
  const calls: string[] = [];
  const as = (caller: string) =>
    vi.fn(async (path: string, init: RequestInit) => {
      const method = init.method ?? "GET";
      calls.push(`${caller} ${method} ${path}`);
      if (method === "GET" && path === "/v1/auth/whoami") return Response.json({ login: caller, admin: false });
      if (method === "POST" && path === "/v1/chats") {
        const body = JSON.parse(String(init.body)) as { title: string; people: string[] };
        const id = next++;
        chats.set(id, { creator: caller, people: new Set([caller, ...body.people]) });
        return Response.json({ id, title: body.title, created_by: caller, people: [...chats.get(id)!.people].map((login) => ({ login })) }, { status: 201 });
      }
      const m = /^\/v1\/chats\/(\d+)(?:\/people\/(.+))?$/.exec(path);
      const chat = m && chats.get(Number(m[1]));
      if (!m || !chat) return new Response("{}", { status: 404 });
      if (!m[2]) return Response.json({ id: Number(m[1]), title: "t", created_by: chat.creator, people: [...chat.people].map((login) => ({ login })) });
      const login = decodeURIComponent(m[2]);
      if (refuse[login]) return new Response("{}", { status: refuse[login] });
      if (method === "PUT") {
        chat.people.add(login);
        return Response.json({ ok: true });
      }
      if (login.toLowerCase() !== caller.toLowerCase() && caller !== chat.creator) return new Response("{}", { status: 403 });
      if (!chat.people.delete(login)) return new Response("{}", { status: 404 });
      return new Response(null, { status: 204 });
    });
  const hub = as("ops");
  const ops: Ops = { hub, login: "ops" };
  return { hub, ops, as, calls, chats, inChat: chats.get(42)!.people };
}

describe("the audience chat follows the space's members", () => {
  it("creates the chat with the members", async () => {
    const { hub } = fakeChatHub([]);
    const chat = await createSpaceChat(hub, "Northwind: graph audience", ["linh", "an", "linh"]);
    expect(chat.id).toBe(43);
    const body = JSON.parse(String(hub.mock.calls[0]![1].body)) as { people: string[]; agents: string[] };
    expect(body).toMatchObject({ people: ["linh", "an"], agents: [] });
  });

  it("reads the ops identity's login from the hub", async () => {
    const { as } = fakeChatHub([]);
    expect(await opsLogin(as("svc-ops"))).toBe("svc-ops");
  });

  it("adds who joined, removes who left, keeps the ops identity, compares logins case-blind", async () => {
    const { ops, inChat } = fakeChatHub(["Linh", "gone"]);
    const out = await reconcileMembers(ops, 42, ["linh", "an"]);
    expect(out).toEqual({ added: ["an"], removed: ["gone"], notAdded: [], notRevoked: [] });
    expect([...inChat].sort()).toEqual(["Linh", "an", "ops"]);
  });

  it("does nothing when they are equal", async () => {
    const { ops, calls } = fakeChatHub(["linh"]);
    expect(await reconcileMembers(ops, 42, ["linh", "ops"])).toEqual({ added: [], removed: [], notAdded: [], notRevoked: [] });
    expect(calls).toEqual(["ops GET /v1/chats/42"]);
  });

  it("reports a removal the hub refuses as access not revoked, never as removed", async () => {
    const { ops } = fakeChatHub(["linh", "gone"], "ops", { gone: 403 });
    expect(await reconcileMembers(ops, 42, ["linh"])).toEqual({ added: [], removed: [], notAdded: [], notRevoked: [{ login: "gone", status: 403 }] });
  });

  it("makes the space's first chat with the ops identity, who is then its creator", async () => {
    const { ops, chats } = fakeChatHub([]);
    const state = await ensureAudienceChat(ops, "Northwind: graph audience", null, ["linh", "an"]);
    expect(state).toMatchObject({ chatId: 43, created: true, reconciled: null });
    expect(state.replaced).toBeUndefined();
    expect(chats.get(43)!.creator).toBe("ops");
    expect([...chats.get(43)!.people].sort()).toEqual(["an", "linh", "ops"]);
  });

  it("reconciles a chat the ops identity made", async () => {
    const { ops, inChat } = fakeChatHub(["linh", "gone"]);
    const state = await ensureAudienceChat(ops, "t", 42, ["linh"]);
    expect(state).toMatchObject({ chatId: 42, created: false, reconciled: { removed: ["gone"], notRevoked: [] } });
    expect(inChat.has("gone")).toBe(false);
  });

  it("follows one person joining or leaving, as the ops identity", async () => {
    const { ops, inChat } = fakeChatHub([]);
    expect(await setChatMember(ops, 42, "linh", true)).toBe("synced");
    expect(inChat.has("linh")).toBe(true);
    expect(await setChatMember(ops, 42, "linh", false)).toBe("synced");
    expect(await setChatMember(ops, 42, "linh", false)).toBe("synced"); // already gone: 404 is what was wanted
    expect(await setChatMember(null, 42, "linh", false)).toBe("not-revoked"); // no ops identity
    expect(await setChatMember(null, 42, "linh", true)).toBe("not-added");
  });
});

describe("a chat a team lead's session made", () => {
  // Before the fix the route made the chat with the lead's session: the lead was its creator, so nobody else could
  // take anyone out, and the lead stayed in it after leaving the space.
  it("refuses the ops identity's removal there, which is reported as access not revoked", async () => {
    const { ops, inChat } = fakeChatHub(["lead", "linh", "gone"], "lead");
    expect(await setChatMember(ops, 42, "gone", false)).toBe("not-revoked");
    expect(inChat.has("gone")).toBe(true);
  });

  it("is replaced by one the ops identity makes, without the people who left, its creator included", async () => {
    const { ops, chats, as } = fakeChatHub(["linh", "gone"], "lead");
    // The lead leaves the space; linh and an are its members now.
    const state = await ensureAudienceChat(ops, "Northwind: graph audience", 42, ["linh", "an"]);
    expect(state).toMatchObject({ chatId: 43, created: true, replaced: { chatId: 42, createdBy: "lead" } });
    const made = chats.get(43)!;
    expect(made.creator).toBe("ops");
    expect([...made.people].sort()).toEqual(["an", "linh", "ops"]);
    // The documents written next name chat:43, which neither the lead nor gone is in.
    const docs = spaceDocs({ ...data(), space: { ...data().space, chatId: state.chatId } });
    expect(new Set(docs.flatMap((d) => d.audience))).toEqual(new Set(["chat:43"]));
    // And from then on a removal through the member route works: the ops identity is the creator.
    expect(await setChatMember(ops, 43, "linh", false)).toBe("synced");
    expect(made.people.has("linh")).toBe(false);
    // A person's session still cannot take others out of the ops identity's chat.
    expect(await setChatMember({ hub: as("lead"), login: "lead" }, 43, "an", false)).toBe("not-revoked");
  });

  it("a route-made chat, a member removed, then kg:sync: the removed member is out", async () => {
    const { ops, chats } = fakeChatHub(["linh", "gone"], "lead");
    expect(await setChatMember(ops, 42, "gone", false)).toBe("not-revoked");
    const state = await ensureAudienceChat(ops, "t", 42, ["linh"]);
    expect([...chats.get(state.chatId)!.people].sort()).toEqual(["linh", "ops"]);
    const again = await ensureAudienceChat(ops, "t", state.chatId, ["linh"]);
    expect(again).toMatchObject({ chatId: state.chatId, created: false, reconciled: { notRevoked: [] } });
  });
});
