import { EventType, type AGUIEvent, type Interrupt } from "@ag-ui/core";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { eventsOf, type ThreadRecord, type ThreadStore } from "@/lib/agui/store";
import { gateOf, PASS_MARK } from "@/lib/create/flow";
import type { CrewInternal, CrewState } from "@/lib/crew/runtime";
import { uploadAsset, partRange } from "@/lib/dam/upload-client";
import { deskOf } from "@/lib/thread/desk-state";
import { threadOfRow, waitingFor } from "@/lib/thread/inbox";
import { blockedEvents, recordDesk, sentEvents, stepSavedEvents, versionEvents, type DeskStore } from "@/lib/thread/record";
import { dropMasked, foldThread, maskDiff, provenanceOf, resumeBody, taskFormat, waitingOf, type ThreadState } from "@/lib/thread/timeline";
import { canSignNow, sign, signoffState, type Signature } from "@/lib/review/signoff";
import { signoffSummary, type ReviewView } from "@/components/thread/useThread";

// The campaign thread as the desk draws it and the points where it waits on a person: the C.R.E.A.T.E dividers, the
// angle's cards, the 28/35 gate (and the 423 behind it), the masked send with its diff and provenance, the crew's
// interrupts and the three signatures. A thread in memory and fetch mocked: nothing leaves the test.

const guard = vi.hoisted(() => ({ total: 26 as number | null, saved: 0 }));
vi.mock("@/lib/guard", () => ({
  guardCampaign: async () => ({
    ok: true,
    role: "member",
    session: { login: "linh", token: "t" },
    campaign: { id: "c1", spaceId: "s1", hubProject: "p1", title: "Autumn card" },
  }),
}));
vi.mock("@/db/client", () => ({ db: () => ({}) }));
// The person's permission profile allows the send: the gate under test answers after it.
vi.mock("@/lib/access/guard", () => ({ refuseWithout: async () => null }));
vi.mock("@/lib/create/store", () => ({
  angleTotal: async () => guard.total,
  angleState: async () => ({ total: guard.total, version: 1, approval: null, approved: true }),
  saveStep: async () => {
    guard.saved += 1;
  },
}));

type Thread = CrewState & { desk?: ReturnType<typeof deskOf> };

function memStore(state: Partial<Thread> = {}) {
  let rec: ThreadRecord<Thread, CrewInternal> = { id: "thread-1", seq: 0, state: state as Thread, internal: {} as CrewInternal };
  const log: { seq: number; event: AGUIEvent }[] = [];
  const store: ThreadStore<Thread, CrewInternal> = {
    async read() {
      return structuredClone(rec);
    },
    async write(fn) {
      const cur = structuredClone(rec);
      const change = fn(cur);
      const events = eventsOf(rec.state, change.state, change.events);
      for (const e of events) log.push({ seq: rec.seq + log.length + 1 - rec.seq, event: e.event });
      rec = { ...rec, seq: rec.seq + events.length, state: change.state ?? rec.state };
      return change.result;
    },
  };
  return { store: store as unknown as DeskStore, log, state: () => rec.state };
}

const masked = { mode: "redact" as const, blocked: false, text: "Owner Lan, account [REDACTED:account_number], revenue [REDACTED:financial_figure].", findings: [{ kind: "account_number" as const, count: 1 }, { kind: "financial_figure" as const, count: 1 }] };

describe("the thread's C.R.E.A.T.E steps and generative cards", () => {
  it("draws a divider per step and the angle's options, choice and scorecard as tool items", async () => {
    const { store, log, state } = memStore({ tasks: {} } as never);
    await recordDesk(store, (cur, desk) => stepSavedEvents(cur, desk, "context", null, { notes: "brief" }, "Linh"));
    const options = [{ key: "A", text: "Travel light" }, { key: "B", text: "Autumn is a destination", est: 30 }];
    await recordDesk(store, (cur, desk) => stepSavedEvents(cur, desk, "angle", null, { options }, "Linh"));
    const scores = { insight: 5, brand_fit: 4, distinctive: 4, simple: 4, channel_fit: 4, feasible: 4, compliant: 5 };
    await recordDesk(store, (cur, desk) => stepSavedEvents(cur, desk, "angle", { options }, { options, chosen: "B", scores, scoreNotes: { insight: "strong" } }, "Linh"));
    const view = foldThread(log);
    const steps = view.items.filter((i) => i.kind === "step");
    expect(steps.map((s) => s.kind === "step" && [s.step, s.n, s.total])).toEqual([
      ["context", 1, 6],
      ["angle", 4, 6],
    ]);
    const tools = view.items.flatMap((i) => (i.kind === "tool" ? [i] : []));
    expect(tools.map((x) => x.name)).toEqual(["step_saved", "angle_options", "angle_choice", "angle_score"]);
    expect((tools[1]!.args as { options: unknown[] }).options).toHaveLength(2);
    expect(tools[3]!.result).toMatchObject({ total: 30, passed: true, passMark: PASS_MARK, by: "Linh" });
    expect((tools[3]!.args as { notes: Record<string, string> }).notes.insight).toBe("strong");
    expect(deskOf(state()).step).toBe("angle");
    expect(view.state?.desk?.step).toBe("angle");
  });

  it("saves the same step twice without a second divider", async () => {
    const { store, log } = memStore();
    await recordDesk(store, (cur, desk) => stepSavedEvents(cur, desk, "research", null, { notes: "a" }, "Linh"));
    await recordDesk(store, (cur, desk) => stepSavedEvents(cur, desk, "research", null, { notes: "b" }, "Linh"));
    expect(foldThread(log).items.filter((i) => i.kind === "step")).toHaveLength(1);
  });
});

describe("the 28/35 gate", () => {
  beforeEach(() => {
    guard.saved = 0;
  });

  it("locks Translate and Execute under 28 and opens them at 28", () => {
    expect(gateOf("translate", 27, true).locked).toBe(true);
    expect(gateOf("execute", null, true).locked).toBe(true);
    expect(gateOf("angle", 10, true).locked).toBe(false);
    expect(gateOf("execute", 28, true).locked).toBe(false);
  });

  it("answers 423 on a save under the mark, and saves nothing", async () => {
    guard.total = 26;
    const { PUT } = await import("@/app/api/campaigns/[id]/steps/[step]/route");
    const req = new Request("https://app.test/x", { method: "PUT", body: JSON.stringify({ payload: { notes: "x" } }) });
    const res = await PUT(req, { params: Promise.resolve({ id: "c1", step: "translate" }) });
    expect(res.status).toBe(423);
    expect(guard.saved).toBe(0);
  });

  it("answers 423 on a send for a production step under the mark, before any fetch", async () => {
    guard.total = 27;
    const fetchSpy = vi.spyOn(globalThis, "fetch");
    const { POST } = await import("@/app/api/campaigns/[id]/dispatch/route");
    const req = new Request("https://app.test/x", { method: "POST", body: JSON.stringify({ step: "execute", target: "hub", text: "make the KV" }) });
    const res = await POST(req, { params: Promise.resolve({ id: "c1" }) });
    expect(res.status).toBe(423);
    expect(fetchSpy).not.toHaveBeenCalled();
    fetchSpy.mockRestore();
  });

  it("waits on the person once the thread reached the angle and it is under the mark", () => {
    expect(waitingOf({ state: null, angleTotal: 26, step: "angle", signoff: null })).toEqual([{ kind: "gate", total: 26, passMark: 28, maxScore: 35, interruptId: null }]);
    expect(waitingOf({ state: null, angleTotal: 26, step: "research", signoff: null })).toEqual([]);
    expect(waitingOf({ state: null, angleTotal: 30, step: "angle", signoff: null })).toEqual([]);
    const gate: Interrupt = { id: "i-gate", reason: "angle_gate", message: "under" } as Interrupt;
    const w = waitingOf({ state: { interrupts: [gate] } as ThreadState, angleTotal: 30, step: "angle", signoff: null });
    expect(w[0]).toMatchObject({ kind: "gate", interruptId: "i-gate", total: 30 });
  });
});

describe("the crew's interrupts", () => {
  const pending = [
    { id: "i1", reason: "dlp_block", message: "blocked" },
    { id: "i2", reason: "approval", message: "approve?" },
  ] as Interrupt[];

  it("lists a DLP block with its held tasks and the final approval", () => {
    const state = { interrupts: pending, tasks: { copy: { key: "copy", blocked: { reason: "dlp_block" } }, "visual-kv": { key: "visual-kv" } } } as unknown as ThreadState;
    const w = waitingOf({ state, angleTotal: 30, step: "execute", signoff: null });
    expect(w).toEqual([
      { kind: "dlp_block", interruptId: "i1", message: "blocked", tasks: ["copy"] },
      { kind: "approval", interruptId: "i2", message: "approve?", tasks: ["copy", "visual-kv"] },
    ]);
  });

  it("answers every pending interrupt in one resume, and a cancel stops them all", () => {
    expect(resumeBody("t1", pending, "i2", { status: "resolved", payload: { approved: false, redo: ["copy"], note: "tone" } })).toEqual({
      threadId: "t1",
      resume: [
        { interruptId: "i1", status: "resolved" },
        { interruptId: "i2", status: "resolved", payload: { approved: false, redo: ["copy"], note: "tone" } },
      ],
    });
    expect(resumeBody("t1", pending, "i1", { status: "cancelled" }).resume.map((r) => r.status)).toEqual(["cancelled", "cancelled"]);
  });

  it("tells Home which threads wait on the person and why", () => {
    const state = { interrupts: [pending[0]], tasks: { copy: { key: "copy", role: "copywriter", status: "running", title: "PR draft" } }, crew: { status: "waiting" } } as unknown as ThreadState;
    expect(waitingFor({ state, angle: 30, status: "in_review", role: "team_lead" }).sort()).toEqual(["dlp_block", "signoff"]);
    expect(waitingFor({ state: null, angle: 30, status: "in_review", role: "member" })).toEqual([]);
    const row = threadOfRow({ id: "c1", title: "Autumn", space: "s", spaceName: "S", role: "member", status: "draft", state, angle: 30 });
    expect(row).toMatchObject({ crew: "waiting", agent: "copy", line: "PR draft", progress: 0, waiting: ["dlp_block"] });
  });
});

describe("the masked send", () => {
  it("shows what the masking removed and put in, word by word", () => {
    const original = "Owner Lan, account 0071 0045, revenue 3.2bn.";
    const parts = maskDiff(original, "Owner Lan, account [ACCOUNT_NO], revenue [INTERNAL_FIGURE].");
    expect(parts.filter((p) => p.op === "del").map((p) => p.text.trim())).toEqual(["0071 0045,", "3.2bn."]);
    expect(parts.filter((p) => p.op === "ins").map((p) => p.text.trim())).toEqual(["[ACCOUNT_NO],", "[INTERNAL_FIGURE]."]);
    expect(parts.filter((p) => p.op !== "del").map((p) => p.text).join("")).toBe("Owner Lan, account [ACCOUNT_NO], revenue [INTERNAL_FIGURE].");
    expect(maskDiff("same text", "same text")).toEqual([{ op: "same", text: "same text" }]);
  });

  it("drops the customer's details altogether on request", () => {
    expect(dropMasked(masked.text)).toBe("Owner Lan, account, revenue.");
    expect(dropMasked("Call [NAME] now")).toBe("Call now");
  });

  it("records who approved the send, to which connector, and gives the version made from it its provenance", async () => {
    const { store, log, state } = memStore();
    let ref = "";
    await recordDesk(store, (cur, desk) => {
      const s = sentEvents(cur, desk, { step: "execute", target: "firefly", text: "@Visual KV for Lan", inspection: masked, by: "Linh", run: null, format: "kv" });
      ref = s.record.ref;
      return s.events;
    });
    expect(ref).toBe("send-1");
    await recordDesk(store, (cur, desk) => versionEvents(cur, desk, { id: "v4", version: 4, format: "kv", from: ref, by: "Linh" }));
    const view = foldThread(log);
    const user = view.items.find((i) => i.kind === "message" && i.role === "user");
    expect(user && user.kind === "message" && user.text).toBe(masked.text);
    const p = provenanceOf({ id: "v4", version: 4, format: "kv", createdBy: "m1" }, state() as ThreadState, { m1: "Linh" });
    expect(p).toEqual({ version: 4, agent: "visual", target: "firefly", maskedBy: "compliance", mode: "redact", approvedBy: "Linh", run: null, author: "Linh" });
    expect(provenanceOf({ id: "v1", version: 1, format: "pr", createdBy: "m2" }, state() as ThreadState, { m2: "Minh" })).toMatchObject({ agent: "copy", target: null, author: "Minh" });
  });

  it("credits a crew task's version to whoever started the run", async () => {
    const tasks = { "visual-kv": { key: "visual-kv", role: "visual", attempts: 2, hubTaskId: "42", status: "done", output: "KV" } };
    const { store, state } = memStore({ tasks, crew: { status: "done", runId: "r1" }, desk: { step: "execute", sends: [], made: {}, runsBy: { r1: "Minh" } } } as never);
    await recordDesk(store, (cur, desk) => versionEvents(cur, desk, { id: "v2", version: 2, format: "kv", from: "task-visual-kv", by: "Linh" }));
    expect(provenanceOf({ id: "v2", version: 2, format: "kv" }, state() as ThreadState, {})).toMatchObject({ target: "hub", mode: "checked", approvedBy: "Minh", run: 42 });
    expect(taskFormat({ key: "visual-kv" })).toBe("kv");
    expect(taskFormat({ key: "copy" })).toBe("pr");
    expect(taskFormat({ key: "visual-poster" })).toBe("pr");
    expect(taskFormat({ key: "x", format: "storyboard" })).toBe("storyboard");
  });

  it("keeps only the kinds of a blocked send, never a value", () => {
    const events = blockedEvents({ seq: 3 } as never, "execute", "hub", { ...masked, mode: "block", blocked: true }, "Linh");
    const result = events.find((e) => e.event.type === EventType.TOOL_CALL_RESULT)!.event as { content: string };
    expect(JSON.parse(result.content)).toEqual({ blocked: true, mode: "block", findings: masked.findings, by: "Linh" });
    expect(result.content).not.toContain("REDACTED");
  });
});

describe("the three-level sign-off by three different people", () => {
  const heads = ["v4"];
  it("takes Team lead, Creative Director and CMO in order, each a different person", () => {
    const history: Signature[] = [];
    const people = [
      { id: "minh", role: "team_lead" as const },
      { id: "linh", role: "creative_director" as const },
      { id: "ha", role: "cmo" as const },
    ];
    for (const who of people) {
      const s = sign(signoffState(history, heads), who, "approved", heads, true);
      expect(s.ok).toBe(true);
      if (s.ok) history.push(s.signature);
    }
    expect(history.map((h) => h.tier)).toEqual(["team_lead", "creative_director", "cmo"]);
    expect(signoffState(history, heads).status).toBe("approved");
  });

  it("refuses the same person twice in a round, a level above the role and an approval before the gates", () => {
    const first = sign(signoffState([], heads), { id: "linh", role: "cmo" }, "approved", heads, true);
    expect(first.ok).toBe(true);
    const history = first.ok ? [first.signature] : [];
    expect(sign(signoffState(history, heads), { id: "linh", role: "cmo" }, "approved", heads, true)).toMatchObject({ ok: false, status: 403 });
    expect(sign(signoffState(history, heads), { id: "an", role: "team_lead" }, "approved", heads, true)).toMatchObject({ ok: false, status: 403 });
    expect(sign(signoffState([], heads), { id: "minh", role: "team_lead" }, "approved", heads, false)).toMatchObject({ ok: false, status: 409 });
    expect(sign(signoffState([], heads), { id: "minh", role: "team_lead" }, "changes_requested", heads, true)).toMatchObject({ ok: false, status: 409 });
  });

  it("lets the viewer sign only their level and only once, as the server's chain says", () => {
    // The server decides who may sign (canSignNow on the campaign's chain); the summary shows its answer.
    const review = (role: ReviewView["role"], me: string, signed: Signature[]): ReviewView => {
      const state = signoffState(signed, ["v4"]);
      return {
        heads: [{ id: "v4", format: "kv", version: 4 }],
        headIds: ["v4"],
        gates: [],
        gatesPassed: true,
        role,
        names: {},
        me,
        canSign: canSignNow(state, { id: me, role }),
        config: { chain: state.chain, gates: [], source: { chain: "default", gates: "default" } },
        signoff: { status: state.status, round: state.round, next: state.next, chain: state.chain, signed: state.signed },
      };
    };
    expect(signoffSummary(review("team_lead", "minh", []))?.canSign).toBe(true);
    expect(signoffSummary(review("member", "an", []))?.canSign).toBe(false);
    const one: Signature[] = [{ round: 1, tier: "team_lead", decision: "approved", actorId: "linh", heads: ["v4"] }];
    expect(signoffSummary(review("cmo", "linh", one))?.canSign).toBe(false);
    expect(signoffSummary(review("cmo", "ha", one))?.canSign).toBe(true);
    const w = waitingOf({ state: null, angleTotal: 30, step: "execute", signoff: signoffSummary(review("cmo", "ha", one)) });
    expect(w).toEqual([{ kind: "signoff", next: "creative_director", label: "Creative Director", canSign: true }]);
  });
});

describe("the Assets store's multipart upload", () => {
  function file(size: number) {
    const bytes = new Uint8Array(size);
    return { name: "kv.png", type: "image/png", size, slice: (a: number, b: number) => new Blob([bytes.slice(a, b)]) };
  }

  it("cuts the file in parts, keeps each ETag and completes", async () => {
    const calls: { url: string; body: unknown }[] = [];
    const f = vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ url, body: typeof init?.body === "string" ? JSON.parse(init.body) : init?.body });
      if (url === "/api/dam/uploads") return Response.json({ assetId: "a1", partSize: 4, partCount: 3 });
      if (url.endsWith("/parts")) return Response.json({ parts: [1, 2, 3].map((n) => ({ partNumber: n, url: `https://store.test/p${n}` })) });
      if (url.startsWith("https://store.test/")) return new Response(null, { status: 200, headers: { ETag: `"e${url.slice(-1)}"` } });
      return Response.json({ ok: true });
    });
    const progress: number[] = [];
    const id = await uploadAsset("lumen", file(10), { fetch: f as unknown as typeof fetch, onProgress: (d) => progress.push(d) });
    expect(id).toBe("a1");
    expect(calls[0]!.body).toEqual({ space: "lumen", name: "kv.png", contentType: "image/png", size: 10 });
    const complete = calls.find((c) => c.url.endsWith("/complete"))!;
    expect(complete.body).toEqual({ parts: [1, 2, 3].map((n) => ({ partNumber: n, etag: `"e${n}"` })) });
    expect(progress.at(-1)).toBe(1);
    expect(partRange(3, 4, 10)).toEqual([8, 10]);
  });

  it("aborts the upload when a part fails", async () => {
    const urls: string[] = [];
    const f = vi.fn(async (url: string) => {
      urls.push(url);
      if (url === "/api/dam/uploads") return Response.json({ assetId: "a2", partSize: 5, partCount: 2 });
      if (url.endsWith("/parts")) return Response.json({ parts: [{ partNumber: 1, url: "https://store.test/p1" }, { partNumber: 2, url: "https://store.test/p2" }] });
      if (url === "https://store.test/p2") return new Response(null, { status: 500 });
      if (url.startsWith("https://store.test/")) return new Response(null, { status: 200, headers: { ETag: '"e"' } });
      return Response.json({ ok: true });
    });
    await expect(uploadAsset("lumen", file(10), { fetch: f as unknown as typeof fetch })).rejects.toThrow("part 2 failed");
    expect(urls).toContain("/api/dam/uploads/a2/abort");
    expect(urls).not.toContain("/api/dam/uploads/a2/complete");
  });
});
