import { randomUUID } from "node:crypto";
import { EventType, type AGUIEvent } from "@ag-ui/core";
import { and, eq } from "drizzle-orm";
import { drizzle } from "drizzle-orm/node-postgres";
import { migrate } from "drizzle-orm/node-postgres/migrator";
import { Pool } from "pg";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import * as schema from "@/db/schema";
import type { Brain } from "@/lib/brain/document";
import { AgentsHalfDone, applyAgentLines, compensate, handlesOf, linesByHandle, revertAgentLines } from "@/lib/curator/agents";
import { addedTerms, brainWithout, brainWithUpdate, instructionsWith, leadershipBlock, templateReverts, templateUpdates } from "@/lib/curator/apply";
import {
  agentOfNote,
  attribute,
  judgedOutputs,
  keptAsIs,
  searchHistory,
  threadSignals,
  withEvidence,
  type HistoryEvent,
  type HistoryThread,
} from "@/lib/curator/history";
import { clusterSignals, nextStrategy, proposalDiff, proposeUpdate, refusal, replayTask, type Applied, type Signal } from "@/lib/curator/loop";
import { latestVersions, type PopTemplate } from "@/lib/pop/library";

// The Curator as a crew agent that learns from the brand space's history: what it reads of the threads (people's
// messages, the app's checks, what the approval sent back), the quotes it shows (each through the DLP inspection,
// pointing back to its thread), the change it proposes to the brain, the templates and the agents' instructions on
// the hub, another fix on request, and the undo of an approved change. No test reaches a real hub: `hub` is a mock.

// The routes run on a real PostgreSQL when TEST_DATABASE_URL names a server this test may create a scratch database
// on; without it that part is skipped.
const admin = process.env.TEST_DATABASE_URL;
const h = vi.hoisted(() => ({
  pool: null as unknown as import("pg").Pool,
  role: "creative_director",
  /** Answers the hub's calls of the routes. */
  hub: null as null | ((path: string, init?: RequestInit) => Promise<Response>),
}));
vi.mock("@/db/client", async () => {
  const { drizzle: d } = await import("drizzle-orm/node-postgres");
  const s = await import("@/db/schema");
  return { db: () => d(h.pool, { schema: s }) };
});
vi.mock("@/lib/session", () => ({ currentSession: async () => ({ token: "t", login: "cd", admin: false, expiresAt: "" }) }));
vi.mock("@/lib/guard", async () => {
  const { db } = await import("@/db/client");
  const { spaces } = await import("@/db/schema");
  const { eq: same } = await import("drizzle-orm");
  return {
    guardSpaceRow: async (_req: Request, slug: string) => {
      const [space] = await db().select().from(spaces).where(same(spaces.slug, slug));
      return { ok: true, session: { token: "t", login: "cd", admin: false, expiresAt: "" }, role: h.role, space };
    },
  };
});
vi.mock("@/lib/hub-as", () => ({
  hubAs: () => async (path: string, init?: RequestInit) => (h.hub ? h.hub(path, init) : Response.json({ detail: "no hub in this test" }, { status: 503 })),
}));

const DAY = 86_400_000;
const NOW = Date.parse("2026-11-26T12:00:00Z");

/** A thread's stored events, numbered, each `step` ms apart from `start`. */
function events(list: AGUIEvent[], start: number, step = 60_000): HistoryEvent[] {
  return list.map((event, i) => ({ seq: i + 1, event, at: start + i * step }));
}

const tool = (id: string, name: string, args: object, result: object): AGUIEvent[] => [
  { type: EventType.TOOL_CALL_START, toolCallId: id, toolCallName: name } as AGUIEvent,
  { type: EventType.TOOL_CALL_ARGS, toolCallId: id, delta: JSON.stringify(args) } as AGUIEvent,
  { type: EventType.TOOL_CALL_END, toolCallId: id } as AGUIEvent,
  { type: EventType.TOOL_CALL_RESULT, toolCallId: id, messageId: `${id}-r`, content: JSON.stringify(result) } as AGUIEvent,
];
const step = (name: string, kind: "STARTED" | "FINISHED"): AGUIEvent =>
  ({ type: kind === "STARTED" ? EventType.STEP_STARTED : EventType.STEP_FINISHED, stepName: name }) as AGUIEvent;
const userSays = (id: string, run: number, text: string): AGUIEvent[] => [
  { type: EventType.TEXT_MESSAGE_START, messageId: id, role: "user", subagentRunId: `hub-run-${run}` } as AGUIEvent,
  { type: EventType.TEXT_MESSAGE_CONTENT, messageId: id, delta: text } as AGUIEvent,
  { type: EventType.TEXT_MESSAGE_END, messageId: id } as AGUIEvent,
];

/** A crew thread: the Copywriter writes copy, is told to drop a phrase, its output fails the brain check and is sent
 * back by a redo; its second output and the Visual's are approved as they are. */
function crewThread(id: string, start: number): HistoryThread {
  return {
    id,
    campaignId: `camp-${id}`,
    state: { tasks: { copy: { role: "copywriter" }, kv: { role: "visual" } } },
    internal: { runs: { "41": { task: "copy" }, "42": { task: "kv" } } },
    events: events(
      [
        step("copy", "STARTED"),
        ...userSays("hub-run-41-u1", 41, 'Drop "zero fees forever" from the subline'),
        ...tool("app-brain_check-1", "brain_check", { task: "copy", of: "output" }, { passed: false, banned: ["zero fees forever"], failed: [] }),
        step("copy", "FINISHED"),
        step("copy", "STARTED"),
        ...tool("app-brain_check-2", "brain_check", { task: "copy", of: "output" }, { passed: true, banned: [], failed: [] }),
        step("copy", "FINISHED"),
        step("kv", "STARTED"),
        ...tool("app-dlp_inspect-1", "dlp_inspect", { task: "kv" }, { blocked: true, findings: [] }),
        ...tool("app-brain_check-3", "brain_check", { task: "kv", of: "output" }, { passed: true, banned: [], failed: [] }),
        step("kv", "FINISHED"),
        { type: EventType.RUN_FINISHED, threadId: id, runId: "r1", result: { approved: true } } as AGUIEvent,
      ],
      start,
    ),
  };
}

const brain = (): Brain => ({
  name: "Lumen",
  layers: [1, 2, 3, 4, 5].map((layer) => ({ layer, title: `L${layer}`, body: `Body ${layer}` })),
  banned: [{ term: "best bank", reason: "superlative" }],
  standards: [],
});

const templates: PopTemplate[] = ["kv-headline", "social-caption"].map((slug, i) => ({
  id: `t${i}`,
  slug,
  version: 1,
  sop: "new_campaign",
  teamSlug: "copy",
  purpose: "p",
  organizationContext: "o",
  promptDetail: `Detail of ${slug}`,
  reuseCount: 10 - i,
}));

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

describe("what the Curator reads of a thread", () => {
  it("judges each output: sent back by a redo, or kept as is by the approval", () => {
    const judged = judgedOutputs(crewThread("t1", NOW - DAY));
    expect(judged.map((j) => [j.role, j.task, j.kept])).toEqual([
      ["copywriter", "copy", false],
      ["copywriter", "copy", true],
      ["visual", "kv", true],
    ]);
  });

  it("takes people's messages, flagged checks, DLP blocks and returned outputs as notes, each pointing to its thread", () => {
    const notes = threadSignals(crewThread("t1", NOW - DAY), null);
    expect(notes.map((n) => [n.source, n.agent, n.threadId])).toEqual([
      ["thread", "copywriter", "t1"],
      ["run", "copywriter", "t1"],
      ["run", "visual", "t1"],
      ["run", "copywriter", "t1"],
    ]);
    expect(notes[0]!.text).toBe('Drop "zero fees forever" from the subline');
    expect(notes[1]!.text).toContain('banned term "zero fees forever"');
    expect(notes[2]!.text).toContain("DLP policy blocked");
    expect(notes[3]!.text).toContain("sent the output of copy back");
  });

  it("reads only what came after the last approved cycle", () => {
    const t = crewThread("t1", NOW - DAY);
    expect(threadSignals(t, NOW)).toEqual([]);
    expect(threadSignals(t, t.events[5]!.at).map((n) => n.source)).not.toContain("thread");
  });

  it("gives each agent a kept-as-is share and a trend over the last 14 days", () => {
    const rows = keptAsIs([crewThread("t1", NOW - 10 * DAY), crewThread("t2", NOW - DAY), crewThread("old", NOW - 30 * DAY)], NOW);
    const copy = rows.find((r) => r.role === "copywriter")!;
    expect([copy.kept, copy.judged, copy.rate]).toEqual([2, 4, 0.5]);
    expect(copy.trend).toHaveLength(7);
    expect(copy.trend.filter((v) => v !== null)).toEqual([0.5, 0.5]);
    expect(rows.find((r) => r.role === "visual")!.rate).toBe(1);
    expect(rows.find((r) => r.role === "lead")!.rate).toBeNull();
  });

  it("names the agent a review note is about, and the agents and threads of a pattern", () => {
    const pin = (id: string, text: string, threadId: string): Signal => ({ source: "pin", id, campaignId: "c", versionId: null, text, threadId });
    expect(agentOfNote(pin("a", "x", "t"), "pr", null)).toBe("copywriter");
    expect(agentOfNote(pin("a", 'Drop "zero fees"', "t"), "kv", "Zero fees for a year")).toBe("copywriter");
    expect(agentOfNote(pin("a", "The hands look wrong", "t"), "kv", "")).toBe("visual");
    const notes = [pin("a", 'Drop "zero fees forever"', "t1"), { ...pin("b", 'Again "zero fees forever"', "t2"), agent: "copywriter" as const }];
    const [p] = attribute(clusterSignals(notes, []), notes.map((n) => ({ ...n, agent: "copywriter" as const })));
    expect(p!.agents).toEqual({ copywriter: 2 });
    expect(p!.threads).toBe(2);
  });
});

describe("the quotes of a finding", () => {
  const notes: Signal[] = [
    { source: "pin", id: "p1", campaignId: "camp-t1", versionId: "v1", text: 'Drop "zero fees forever", call 0901 234 567', threadId: "t1", agent: "copywriter", at: NOW - 2 * DAY },
    { source: "return", id: "p2", campaignId: "camp-t1", versionId: "v2", text: 'Again "zero fees forever"', threadId: "t1", agent: "copywriter", at: NOW - DAY },
  ];

  it("asks the hub's history search under the seam's path, with the sources and the window as a query", async () => {
    const hub = vi.fn(async () => json({ total: 7, hits: [{ source: "run", at: "2026-11-25T10:00:00Z", role: "user", text: "«zero fees» again", run_id: 42 }] }));
    const out = await searchHistory(hub, "lumen", '"zero fees forever"', { since: "2026-11-12", limit: 5 });
    expect(out?.total).toBe(7);
    expect(out?.hits[0]).toMatchObject({ source: "run", run_id: 42, chat_id: null });
    const [path, init] = hub.mock.calls[0]! as unknown as [string, RequestInit];
    const url = new URL(path, "http://hub");
    expect(url.pathname).toBe("/v1/projects/lumen/curator/history/search");
    expect(url.searchParams.get("q")).toBe('"zero fees forever"');
    expect(url.searchParams.getAll("source")).toEqual(["run", "chat"]);
    expect(url.searchParams.get("since")).toBe("2026-11-12");
    expect(url.searchParams.get("limit")).toBe("5");
    expect(init.method).toBe("GET");
  });

  it("goes on without the history when the hub refuses it", async () => {
    expect(await searchHistory(async () => json({ detail: "no" }, 403), "lumen", "x")).toBeNull();
  });

  it("puts every quote through the DLP inspection and points hub hits back to their thread", async () => {
    const inspected: string[] = [];
    const hub = vi.fn(async (path: string, init: RequestInit) => {
      if (path.includes("/curator/history/search")) {
        return json({ total: 9, hits: [{ source: "run", at: "2026-11-25T10:00:00Z", text: "«zero fees forever» in the kv", run_id: 42 }, { source: "chat", text: "elsewhere", run_id: null, chat_id: 3 }] });
      }
      const { text } = JSON.parse(String(init.body)) as { text: string };
      inspected.push(text);
      if (text.includes("in the kv")) return json({ mode: "block", blocked: true, text: "", findings: [{}] });
      return json({ mode: "mask", blocked: false, text: text.replace(/\d{4} \d{3} \d{3}/, "[phone]"), findings: [] });
    });
    const threads = [crewThread("t1", NOW - DAY)];
    const [p] = await withEvidence(clusterSignals(notes, []), notes, { hub, project: "lumen", threads, since: "2026-11-12" });
    expect(p!.historyHits).toBe(9);
    expect(p!.agents).toEqual({ copywriter: 2 });
    expect(p!.quotes!.map((q) => [q.source, q.threadId, q.withheld])).toEqual([
      ["return", "t1", null],
      ["pin", "t1", null],
      ["hub", "t1", "blocked"],
    ]);
    expect(p!.quotes![1]!.text).toBe('Drop "zero fees forever", call [phone]');
    expect(p!.quotes![2]!.text).toBeNull();
    // The hit of another chat has no thread of the space and is not quoted; the hit of run 42 is, without its marks.
    expect(inspected).toEqual([notes[1]!.text, notes[0]!.text, "zero fees forever in the kv"]);
  });

  it("withholds every quote when the space has no hub project, and when the inspection fails", async () => {
    const [p] = await withEvidence(clusterSignals(notes, []), notes, { hub: null, project: null, threads: [], since: null });
    expect(p!.quotes!.every((q) => q.text === null && q.withheld === "no_project")).toBe(true);
    expect(p!.historyHits).toBeNull();
    const down = async () => json({}, 503);
    const [q] = await withEvidence(clusterSignals(notes, []), notes, { hub: down, project: "lumen", threads: [], since: null });
    expect(q!.quotes!.every((x) => x.text === null && x.withheld === "unavailable")).toBe(true);
  });
});

describe("the change the Curator proposes", () => {
  const notes: Signal[] = [
    { source: "pin", id: "p1", campaignId: "c", versionId: "v1", text: 'Drop "zero fees forever"', agent: "copywriter" },
    { source: "return", id: "p2", campaignId: "c", versionId: "v2", text: 'Again "zero fees forever"', agent: "copywriter" },
  ];
  const patterns = attribute(clusterSignals(notes, []), notes);

  it("writes into the brain, the templates and the instructions of the agent the pattern is about", () => {
    const p = proposeUpdate(patterns, latestVersions(templates));
    expect(p.strategy).toBe("brain");
    expect(p.addBanned.map((b) => b.term)).toEqual(["zero fees forever"]);
    expect(p.agents).toEqual([{ role: "copywriter", line: "Reviewers returned work for: zero fees forever. Avoid each of them." }]);
    expect(replayTask(patterns, p, [{ versionId: "v1", text: "Zero fees forever" }])).toContain("Proposed agent instructions");
  });

  it("tries another fix on request: the agents' instructions, then the templates alone, then none is left", () => {
    expect(nextStrategy("brain")).toBe("agents");
    const agents = proposeUpdate(patterns, latestVersions(templates), 5, "agents");
    expect([agents.addBanned, agents.leadershipLines]).toEqual([[], []]);
    expect(agents.agents![0]!.line).toContain("Check your output");
    const tpl = proposeUpdate(patterns, latestVersions(templates), 5, "templates");
    expect([tpl.addBanned.length, tpl.leadershipLines.length, tpl.agents!.length, tpl.prompts.length]).toEqual([0, 0, 0, 2]);
    expect(nextStrategy("templates")).toBeNull();
    const open = { step: "cluster" as const, status: "open" as const, replay: null };
    expect(refusal({ ...open, step: "capture", proposal: null }, "revise")).toBe("group the repeats first");
    expect(refusal({ ...open, proposal: agents }, "revise")).toBeNull();
    expect(refusal({ ...open, proposal: tpl }, "revise")).toBe("every fix was tried: approve one or reject the cycle");
  });

  it("shows the change as a diff of the brain, each template's next version and each agent's instructions", () => {
    const diff = proposalDiff(proposeUpdate(patterns, latestVersions(templates), 1), { space: "lumen", templates, handles: handlesOf("lumen"), day: "2026-11-26" });
    expect(diff.map((b) => [b.target, b.title])).toEqual([
      ["brain", "brain / lumen / layer-2 / banned terms"],
      ["brain", "brain / lumen / layer-5 / leadership standards"],
      ["pop", "pop / kv-headline / v1 to v2"],
      ["agent", `agents / ${handlesOf("lumen").copywriter} / instructions`],
    ]);
    expect(diff[0]!.lines).toEqual([{ op: "+", text: '"zero fees forever"  (returned 2 times in review)' }]);
    expect(diff[2]!.lines[0]).toEqual({ op: " ", text: "Detail of kv-headline" });
  });
});

describe("the approval and its undo", () => {
  const proposal = {
    addBanned: [{ term: "zero fees forever", reason: "returned" }, { term: "Best Bank", reason: "dup" }],
    leadershipLines: ["Check the disclaimer."],
    prompts: [{ slug: "kv-headline", fromVersion: 1, appendix: "Avoid: zero fees forever." }],
    agents: [{ role: "copywriter" as const, line: "Avoid: zero fees forever." }],
  };

  it("takes back exactly what the approval wrote into the brain, and keeps what was edited since", () => {
    const before = brain();
    const after = brainWithUpdate(before, proposal, "2026-11-26");
    const applied: Applied = { day: "2026-11-26", banned: addedTerms(before, proposal), block: leadershipBlock(proposal, "2026-11-26"), templates: [], agents: [] };
    expect(applied.banned).toEqual(["zero fees forever"]);
    expect(brainWithout(after, applied)).toEqual(before);
    const edited = { ...after, banned: [...after.banned, { term: "free", reason: "admin" }] };
    expect(brainWithout(edited, applied).banned.map((b) => b.term)).toEqual(["best bank", "free"]);
  });

  it("gives each template it moved a next version with the text before it, unless it moved again since", () => {
    const [up] = templateUpdates(templates, proposal);
    const all = [...templates, { ...templates[0]!, id: "t9", ...up! }];
    const applied: Applied = { day: "d", banned: [], block: null, templates: [{ slug: "kv-headline", version: 2, fromVersion: 1 }], agents: [] };
    const { back, left } = templateReverts(all, applied);
    expect(back.map((b) => [b.slug, b.version, b.promptDetail])).toEqual([["kv-headline", 3, "Detail of kv-headline"]]);
    expect(left).toEqual([]);
    const moved = [...all, { ...templates[0]!, id: "t10", version: 3, promptDetail: "edited" }];
    expect(templateReverts(moved, applied)).toEqual({ back: [], left: ["kv-headline"] });
  });

  it("adds the lines to an agent's instructions once", () => {
    const once = instructionsWith("Write short copy.", ["Avoid: zero fees forever."]);
    expect(once).toBe("Write short copy.\n\nCurator:\n- Avoid: zero fees forever.");
    expect(instructionsWith(once, ["Avoid: zero fees forever."])).toBe(once);
  });

  /** A hub of agent profiles that refuses the PATCH of `refuse` with `status`; a writer of the project gets a 403. */
  function profiles(refuse?: string, status = 409) {
    const store = new Map<string, { instructions: string; version: number }>([
      [handlesOf("lumen").copywriter!, { instructions: "Write short copy.", version: 3 }],
      [handlesOf("lumen").visual!, { instructions: "Draw.", version: 1 }],
    ]);
    const hub = vi.fn(async (path: string, init: RequestInit) => {
      const handle = decodeURIComponent(path.split("/").pop()!);
      const p = store.get(handle);
      if (!p) return json({ detail: "no such agent" }, 404);
      if (init.method === "GET") return json({ handle, ...p });
      const body = JSON.parse(String(init.body)) as { instructions: string; if_version: number };
      if (handle === refuse) return json({ detail: "refused" }, status);
      if (body.if_version !== p.version) return json({ detail: "version moved" }, 409);
      store.set(handle, { instructions: body.instructions, version: p.version + 1 });
      return json({ handle, ...store.get(handle) });
    });
    return { hub, store };
  }

  it("changes the agents' instructions on the hub with if_version, and the undo puts them back", async () => {
    const { hub, store } = profiles();
    const lines = [...proposal.agents, { role: "visual" as const, line: "Check the hands." }];
    expect([...linesByHandle("lumen", lines).keys()]).toEqual([handlesOf("lumen").copywriter, handlesOf("lumen").visual]);
    const { agents: applied, needAdmin } = await applyAgentLines(hub, "lumen", "lumen", lines);
    expect(needAdmin).toEqual([]);
    expect(applied.map((a) => a.handle)).toEqual([handlesOf("lumen").copywriter, handlesOf("lumen").visual]);
    expect(store.get(handlesOf("lumen").copywriter!)!.instructions).toContain("- Avoid: zero fees forever.");
    const patch = hub.mock.calls.find(([, init]) => init.method === "PATCH")!;
    expect(patch[0]).toBe(`/v1/projects/lumen/agents/${handlesOf("lumen").copywriter}`);
    expect(JSON.parse(String(patch[1].body))).toMatchObject({ if_version: 3 });
    // An admin edits the Visual's instructions meanwhile: the undo keeps that edit and names it.
    store.set(handlesOf("lumen").visual!, { instructions: "Draw. Edited.", version: 9 });
    expect(await revertAgentLines(hub, "lumen", applied)).toEqual({ reverted: [handlesOf("lumen").copywriter], left: [handlesOf("lumen").visual], needAdmin: [] });
    expect(store.get(handlesOf("lumen").copywriter!)!.instructions).toBe("Write short copy.");
  });

  it("is all or nothing on the hub: a refusal puts back the agents already changed and throws", async () => {
    const { hub, store } = profiles(handlesOf("lumen").visual);
    const lines = [...proposal.agents, { role: "visual" as const, line: "Check the hands." }];
    const e = await applyAgentLines(hub, "lumen", "lumen", lines).catch((x: unknown) => x);
    expect(e).toBeInstanceOf(AgentsHalfDone);
    expect([(e as AgentsHalfDone).message, (e as AgentsHalfDone).kept]).toEqual([`the hub refused to update @${handlesOf("lumen").visual} (409)`, []]);
    expect(store.get(handlesOf("lumen").copywriter!)!.instructions).toBe("Write short copy.");
    expect(store.get(handlesOf("lumen").visual!)!.instructions).toBe("Draw.");
  });

  it("leaves an agent the hub keeps for its admins out, and changes the rest", async () => {
    // The Creative Director is a writer on the hub project: the hub answers 403 to an edit of an agent profile.
    const { hub, store } = profiles(handlesOf("lumen").visual, 403);
    const lines = [...proposal.agents, { role: "visual" as const, line: "Check the hands." }];
    const out = await applyAgentLines(hub, "lumen", "lumen", lines);
    expect(out.agents.map((a) => a.handle)).toEqual([handlesOf("lumen").copywriter]);
    expect(out.needAdmin).toEqual([handlesOf("lumen").visual]);
    expect(store.get(handlesOf("lumen").copywriter!)!.instructions).toContain("- Avoid: zero fees forever.");
    expect(store.get(handlesOf("lumen").visual!)!.instructions).toBe("Draw.");
  });

  it("undoes all the agents or none: a refusal gives the agents already put back the approval's text again", async () => {
    const { hub, store } = profiles();
    const lines = [...proposal.agents, { role: "visual" as const, line: "Check the hands." }];
    const { agents: applied } = await applyAgentLines(hub, "lumen", "lumen", lines);
    const after = (h: string) => store.get(h)!.instructions;
    const wrote = applied.map((a) => after(a.handle));
    const refusing = vi.fn(async (path: string, init: RequestInit) =>
      init.method === "PATCH" && path.endsWith(encodeURIComponent(handlesOf("lumen").visual!)) ? json({ detail: "busy" }, 503) : hub(path, init),
    );
    const e = await revertAgentLines(refusing, "lumen", applied).catch((x: unknown) => x);
    expect(e).toBeInstanceOf(AgentsHalfDone);
    expect((e as AgentsHalfDone).kept).toEqual([]);
    expect(applied.map((a) => after(a.handle))).toEqual(wrote);
  });

  it("names the agents it could not put back when the hub refuses that too", async () => {
    const { hub, store } = profiles();
    const { agents: applied } = await applyAgentLines(hub, "lumen", "lumen", proposal.agents);
    let patches = 0;
    // The first PATCH (the undo) passes, every one after it fails.
    const flaky = vi.fn(async (path: string, init: RequestInit) => (init.method === "PATCH" && patches++ > 0 ? json({ detail: "down" }, 503) : hub(path, init)));
    const e = await revertAgentLines(flaky, "lumen", [...applied, { handle: handlesOf("lumen").visual!, before: "Draw.", after: "Draw." }]).catch((x: unknown) => x);
    expect((e as AgentsHalfDone).kept).toEqual([handlesOf("lumen").copywriter]);
    expect(store.get(handlesOf("lumen").copywriter!)!.instructions).toBe("Write short copy.");
  });

  it("puts the hub back when the database cannot record what changed there", async () => {
    const { hub, store } = profiles();
    const { agents: applied } = await applyAgentLines(hub, "lumen", "lumen", proposal.agents);
    expect(await compensate(hub, "lumen", applied, "before")).toEqual([]);
    expect(store.get(handlesOf("lumen").copywriter!)!.instructions).toBe("Write short copy.");
    // An admin edited it meanwhile: the edit stays and the agent is named.
    store.set(handlesOf("lumen").copywriter!, { instructions: "Edited.", version: 7 });
    expect(await compensate(hub, "lumen", applied, "after")).toEqual([handlesOf("lumen").copywriter]);
    expect(store.get(handlesOf("lumen").copywriter!)!.instructions).toBe("Edited.");
  });

  it("undoes only an approved cycle that kept what it wrote", () => {
    const c = { step: "approve" as const, replay: null };
    const applied: Applied = { day: "d", banned: [], block: null, templates: [], agents: [] };
    expect(refusal({ ...c, status: "approved", applied }, "revert")).toBeNull();
    expect(refusal({ ...c, status: "approved", applied: null }, "revert")).toBe("this cycle was approved before undo was kept: nothing to take back");
    expect(refusal({ ...c, status: "reverted", applied }, "revert")).toBe("already undone");
    expect(refusal({ ...c, status: "rejected" }, "revert")).toBe("only an approved cycle can be undone");
    expect(refusal({ step: "replay", status: "reverted", replay: null }, "approve")).toBe("this cycle is reverted");
  });
});

const scratch = `cw_test_${randomUUID().replace(/-/g, "").slice(0, 12)}`;
const ctx = (params: Record<string, string>) => ({ params: Promise.resolve(params) }) as never;
const post = (body: unknown) =>
  new Request("https://app.test/x", { method: "POST", headers: { host: "app.test", origin: "https://app.test" }, body: JSON.stringify(body) });
const get = () => new Request("https://app.test/x", { headers: { host: "app.test" } });
const db = () => drizzle(h.pool, { schema });

describe.skipIf(!admin)("the Curator's routes on PostgreSQL", () => {
  let adminPool: Pool;
  const ids: Record<string, string> = {};
  const proposal = {
    addBanned: [{ term: "zero fees forever", reason: "returned 2 times in review" }],
    leadershipLines: ["Never promise zero fees forever."],
    prompts: [{ slug: "kv-headline", fromVersion: 1, appendix: "Avoid: zero fees forever." }],
    agents: [{ role: "copywriter" as const, line: "Avoid: zero fees forever." }],
    strategy: "brain" as const,
  };
  const replayed = { mode: "sandbox" as const, state: "done" as const, verdict: { armA: 1, armB: 3, total: 3, won: true } };

  beforeAll(async () => {
    adminPool = new Pool({ connectionString: admin, max: 1 });
    await adminPool.query(`CREATE DATABASE ${scratch}`);
    const url = new URL(admin!);
    url.pathname = `/${scratch}`;
    h.pool = new Pool({ connectionString: url.toString(), max: 8 });
    await migrate(drizzle(h.pool), { migrationsFolder: "drizzle" });
    const [m] = await db().insert(schema.members).values({ hubLogin: "cd", displayName: "CD" }).returning({ id: schema.members.id });
    ids.cd = m!.id;
    for (const [slug, hubProject] of [["lumen-plain", null], ["lumen-hubbed", "lumen-hub"]] as const) {
      const [sp] = await db().insert(schema.spaces).values({ slug, name: slug, hubProject }).returning({ id: schema.spaces.id });
      ids[slug] = sp!.id;
      await db()
        .insert(schema.knowledgeLayers)
        .values([1, 2, 3, 4, 5].map((layer) => ({ spaceId: sp!.id, layer, title: `Layer ${layer}`, body: `body ${layer}` })));
      await db()
        .insert(schema.popPrompts)
        .values({ spaceId: sp!.id, slug: "kv-headline", version: 1, purpose: "p", organizationContext: "o", promptDetail: "Write the headline.", createdBy: ids.cd });
    }
  }, 60_000);

  afterAll(async () => {
    await h.pool?.end();
    await adminPool?.query(`DROP DATABASE IF EXISTS ${scratch}`);
    await adminPool?.end();
  });

  beforeEach(() => {
    h.hub = null;
    h.role = "creative_director";
  });

  const cycleOf = async (spaceId: string) => {
    const [c] = await db()
      .insert(schema.curatorCycles)
      .values({ spaceId, step: "replay", createdBy: ids.cd!, proposal, replay: replayed })
      .returning({ id: schema.curatorCycles.id });
    return c!.id;
  };

  it("applies the brain and the templates in one transaction, and the undo takes exactly that back", async () => {
    const { loadBrain } = await import("@/lib/brain/store");
    const space = { id: ids["lumen-plain"]!, name: "lumen-plain" };
    const before = await loadBrain(db(), space);
    const id = await cycleOf(space.id);
    const { POST } = await import("@/app/api/curator/[id]/route");

    const res = await POST(post({ action: "approve" }), ctx({ id }));
    expect(res.status).toBe(200);
    const approved = await res.json();
    expect(approved.status).toBe("approved");
    expect(approved.applied).toMatchObject({ banned: ["zero fees forever"], templates: [{ slug: "kv-headline", version: 2, fromVersion: 1 }], agents: [] });
    expect(approved.agentsSkipped).toMatch(/no hub project/);
    expect((await loadBrain(db(), space)).banned.map((b) => b.term)).toContain("zero fees forever");

    const undo = await POST(post({ action: "revert" }), ctx({ id }));
    expect(undo.status).toBe(200);
    expect((await undo.json()).templates).toEqual([{ slug: "kv-headline", version: 3 }]);
    expect(await loadBrain(db(), space)).toEqual(before);
    const v3 = await db()
      .select()
      .from(schema.popPrompts)
      .where(and(eq(schema.popPrompts.spaceId, space.id), eq(schema.popPrompts.version, 3)));
    expect(v3[0]!.promptDetail).toBe("Write the headline.");
    const [row] = await db().select().from(schema.curatorCycles).where(eq(schema.curatorCycles.id, id));
    expect([row!.status, row!.revertedBy]).toEqual(["reverted", ids.cd]);

    const again = await POST(post({ action: "revert" }), ctx({ id }));
    expect([again.status, (await again.json()).error]).toEqual([409, "already undone"]);
  });

  it("writes nothing when the hub refuses an agent's instructions: the cycle stays open", async () => {
    const { loadBrain } = await import("@/lib/brain/store");
    const space = { id: ids["lumen-hubbed"]!, name: "lumen-hubbed" };
    const before = await loadBrain(db(), space);
    const id = await cycleOf(space.id);
    h.hub = async (path, init) =>
      init?.method === "PATCH" ? Response.json({ detail: "version moved" }, { status: 409 }) : Response.json({ handle: path.split("/").pop(), instructions: "Write.", version: 1 });
    const { POST } = await import("@/app/api/curator/[id]/route");
    const res = await POST(post({ action: "approve" }), ctx({ id }));
    expect(res.status).toBe(502);
    expect((await res.json()).error).toMatch(/nothing was applied/);
    expect(await loadBrain(db(), space)).toEqual(before);
    const [row] = await db().select().from(schema.curatorCycles).where(eq(schema.curatorCycles.id, id));
    expect([row!.status, row!.applied]).toEqual(["open", null]);
    const versions = await db().select().from(schema.popPrompts).where(eq(schema.popPrompts.spaceId, space.id));
    expect(versions).toHaveLength(1);
    await db().update(schema.curatorCycles).set({ status: "rejected" }).where(eq(schema.curatorCycles.id, id));
  });

  it("lets a Creative Director who is not a hub admin approve: the agents wait for an admin, the rest applies", async () => {
    const { loadBrain } = await import("@/lib/brain/store");
    const space = { id: ids["lumen-hubbed"]!, name: "lumen-hubbed" };
    const id = await cycleOf(space.id);
    // A writer of the hub project: it may read the agent profiles, editing one is for the project's admins.
    const patches: string[] = [];
    h.hub = async (path, init) => {
      if (path.includes("/agents/")) {
        if (init?.method === "PATCH") {
          patches.push(path);
          return Response.json({ detail: "only a project admin can do editing" }, { status: 403 });
        }
        return Response.json({ handle: path.split("/").pop(), instructions: "Write.", version: 1 });
      }
      return Response.json({ detail: "not in this test" }, { status: 503 });
    };
    const { POST } = await import("@/app/api/curator/[id]/route");
    const res = await POST(post({ action: "approve" }), ctx({ id }));
    expect(res.status).toBe(200);
    const body = await res.json();
    expect(patches).toHaveLength(1);
    expect([body.status, body.agents, body.needAdmin]).toEqual(["approved", [], [handlesOf("lumen-hubbed").copywriter]]);
    expect(body.agentsSkipped).toMatch(/only an admin of the hub project/);
    expect(body.applied).toMatchObject({ banned: ["zero fees forever"], agents: [] });
    expect((await loadBrain(db(), space)).banned.map((b) => b.term)).toContain("zero fees forever");
    const undo = await POST(post({ action: "revert" }), ctx({ id }));
    expect(undo.status).toBe(200);
    expect(patches).toHaveLength(1);
  });

  it("asks for another fix: the next strategy, to be replayed before anyone approves it", async () => {
    const id = await cycleOf(ids["lumen-plain"]!);
    const { POST } = await import("@/app/api/curator/[id]/route");
    const res = await POST(post({ action: "revise" }), ctx({ id }));
    expect(res.status).toBe(200);
    const row = await res.json();
    expect([row.step, row.replay, row.proposal.strategy, row.proposal.addBanned]).toEqual(["cluster", null, "agents", []]);
    const early = await POST(post({ action: "approve" }), ctx({ id }));
    expect(early.status).toBe(409);
    await db().update(schema.curatorCycles).set({ status: "rejected" }).where(eq(schema.curatorCycles.id, id));
  });

  it("shows the board: the cycle's diff, each agent's kept-as-is row and when the next cycle is due", async () => {
    await cycleOf(ids["lumen-plain"]!);
    h.role = "team_lead";
    const { GET } = await import("@/app/api/spaces/[slug]/curator/route");
    const res = await GET(get(), ctx({ slug: "lumen-plain" }));
    expect(res.status).toBe(200);
    const board = await res.json();
    expect(board.diff.map((b: { target: string }) => b.target)).toEqual(["brain", "brain", "pop", "agent"]);
    expect(board.kept).toHaveLength(6);
    expect(board.number).toBeGreaterThan(1);
    expect(Date.parse(board.nextAt)).toBeGreaterThan(Date.now());
  });

  it("answers Ask Curator without a hub project with a count, the text withheld", async () => {
    h.role = "team_lead";
    await db()
      .update(schema.curatorCycles)
      .set({ signals: [{ source: "pin", id: "p1", campaignId: "c", versionId: null, text: "Drop zero fees forever" }] })
      .where(and(eq(schema.curatorCycles.spaceId, ids["lumen-plain"]!), eq(schema.curatorCycles.status, "open")));
    const { POST } = await import("@/app/api/spaces/[slug]/curator/ask/route");
    const res = await POST(post({ q: "zero fees" }), ctx({ slug: "lumen-plain" }));
    expect(res.status).toBe(200);
    const out = await res.json();
    expect([out.mode, out.total]).toEqual(["local", 1]);
    expect(out.quotes[0]).toMatchObject({ text: null, withheld: "no_project" });
  });
});
