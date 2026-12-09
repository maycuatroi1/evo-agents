import { describe, expect, it, vi } from "vitest";
import { checkBrain } from "@/lib/brain/check";
import { angleApprovalRefusal, angleStateOf, approveAngle, maySignAngle, nextAnglePayload } from "@/lib/create/angle";
import { gateOf, PASS_MARK } from "@/lib/create/flow";
import { eventsOf, type ThreadRecord, type ThreadStore } from "@/lib/agui/store";
import { crewOf } from "@/lib/crew/profiles";
import { CrewRuntime, initialCrewInternal, initialCrewState, type CampaignFacts, type CrewInternal, type CrewState } from "@/lib/crew/runtime";
import { allPassed, approvable, approvalHolds, GATES, runGates, type GateInput, type GateResult } from "@/lib/review/gates";
import { findPlaceholders, placeholderHits } from "@/lib/review/placeholders";
import { sign, signoffState } from "@/lib/review/signoff";
import { figuresIn, hasDisclaimer, measureSvg, offFonts, offPalette, outsideSafeArea } from "@/lib/rules/measure";
import { checkVersion, CheckSchema, DEFAULT_DISCLAIMERS, needsVision, sandboxTranslate, type BrandRule, type RuleTarget } from "@/lib/rules/model";
import { waitingOf } from "@/lib/thread/timeline";

const server = vi.hoisted(() => ({ role: "creative_director", total: 31 as number | null, approved: false, saved: 0 }));
vi.mock("@/lib/guard", () => ({
  guardCampaign: async () => ({
    ok: true,
    role: server.role,
    session: { login: "lan", token: "t" },
    campaign: { id: "c1", spaceId: "s1", hubProject: "p1", title: "Autumn card" },
  }),
}));
vi.mock("@/db/client", () => ({ db: () => ({}) }));
vi.mock("@/lib/create/store", () => ({
  angleState: async () => ({ total: server.total, version: 1, approval: null, approved: server.approved }),
  memberId: async () => "m-cd",
  saveStep: async () => {
    server.saved += 1;
  },
}));

const clean = "Mở tài khoản Lumen trong vài phút: đăng ký ngay.";
const ready: GateInput = {
  filledSteps: ["context", "research", "empathy", "angle", "execute"],
  angleTotal: PASS_MARK,
  brain: checkBrain(clean, { banned: [], standards: [] }),
  dlp: { mode: "block", blocked: false, text: clean, findings: [] },
  formatsNeeded: ["kv"],
  formatsDelivered: ["kv"],
  openPins: 0,
};

const rule = (checks: BrandRule["checks"], over: Partial<BrandRule> = {}): BrandRule => ({
  id: "r-1",
  kind: "rule",
  subtype: "banned_claims",
  title: "Rule",
  text: "Rule",
  scope: ["all"],
  onViolation: "block",
  status: "active",
  checks,
  assetIds: [],
  ...over,
});

const still = (o: { fill?: string; font?: string; x?: number; logoX?: number } = {}) =>
  `<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="1000" viewBox="0 0 1000 1000">` +
  `<rect width="1000" height="1000" fill="${o.fill ?? "#0a3d62"}"/>` +
  `<g font-family="${o.font ?? "Inter"}, sans-serif" font-size="40">` +
  `<text x="${o.x ?? 100}" y="200" fill="#ffffff">Lãi suất ưu đãi</text>` +
  `<text x="100" y="900" fill="#ffffff" fill-opacity="0.5">placeholder label</text>` +
  `</g>` +
  `<image data-lock="master" href="data:," x="${o.logoX ?? 820}" y="80" width="100" height="60"/>` +
  `</svg>`;

const target = (over: Partial<RuleTarget> = {}): RuleTarget => ({ id: "v-1", format: "kv", body: null, note: null, assetId: "a-1", ...over });

describe("placeholders hold the sign-off", () => {
  it("finds [TÊN_IN_HOA] and [RATE_24M] tokens, once each, in order", () => {
    expect(findPlaceholders("Vay [TÊN_SẢN_PHẨM] với lãi [RATE_24M], [RATE_24M] cố định")).toEqual(["[TÊN_SẢN_PHẨM]", "[RATE_24M]"]);
    expect(findPlaceholders("[Ghi chú] và [a] không phải placeholder")).toEqual([]);
    expect(findPlaceholders("Giá {{price}} và <<name>>, TBD")).toEqual(["{{price}}", "<<name>>", "TBD"]);
  });

  it("reads placeholders from every live version's body and note, by format", () => {
    expect(
      placeholderHits([
        { format: "kv", body: "Lãi [RATE_24M]", note: null },
        { format: "social", body: "Ổn", note: "Hỏi lại [TÊN_IN_HOA]" },
      ]),
    ).toEqual([
      { format: "kv", token: "[RATE_24M]" },
      { format: "social", token: "[TÊN_IN_HOA]" },
    ]);
  });

  it("fails the banned gate on a placeholder left in the copy", () => {
    const gates = runGates({ ...ready, copyPlaceholders: [{ format: "kv", token: "[RATE_24M]" }] });
    const banned = gates.find((g) => g.key === "banned")!;
    expect(banned.passed).toBe(false);
    expect(banned.detail).toContain("placeholder [RATE_24M] in the kv");
    expect(allPassed(runGates(ready))).toBe(true);
  });

  it("holds the approval on a placeholder even when the banned gate is off", () => {
    const enabled = GATES.map((g) => g.key).filter((k) => k !== "banned");
    const gates = runGates(ready, enabled);
    expect(allPassed(gates)).toBe(true);
    const placeholders = [{ format: "kv", token: "[TÊN_IN_HOA]" }];
    expect(approvable(gates, placeholders)).toBe(false);
    expect(approvalHolds(gates, placeholders)).toEqual([{ key: "placeholders", label: "No placeholder left", detail: "[TÊN_IN_HOA] in the kv" }]);
    expect(approvable(gates, [])).toBe(true);
  });

  it("refuses the approval signature while a placeholder is left", () => {
    const gates = runGates({ ...ready, copyPlaceholders: [{ format: "kv", token: "[RATE_24M]" }] });
    const placeholders = [{ format: "kv", token: "[RATE_24M]" }];
    const state = signoffState([], ["v-1"]);
    const out = sign(state, { id: "m-1", role: "cmo" }, "approved", ["v-1"], approvable(gates, placeholders), null, approvalHolds(gates, placeholders));
    expect(out).toMatchObject({ ok: false, status: 409 });
    expect(out.ok ? "" : out.error).toContain("[RATE_24M]");
  });
});

describe("a figure needs its disclaimer", () => {
  const disclaimer = rule([{ kind: "figures_disclaimer", label: "A figure carries its disclaimer", disclaimers: DEFAULT_DISCLAIMERS }]);

  it("finds rates, amounts and terms in a copy", () => {
    expect(figuresIn("Lãi 6,5% trong 24 tháng, hạn mức 500 triệu, phí $20")).toEqual(["6,5%", "24 tháng", "500 triệu", "$20"]);
    expect(figuresIn("Mở tài khoản trong vài phút")).toEqual([]);
  });

  it("blocks a copy that states a figure without a disclaimer", () => {
    expect(checkVersion(disclaimer, target({ assetId: null, body: "Lãi suất chỉ 6,5%/năm" }))).toEqual({ outcome: "block", detail: "6,5% without a disclaimer" });
  });

  it("passes a figure with a disclaimer, accents and case folded, and a copy with no figure", () => {
    expect(hasDisclaimer("Lãi 6,5%. ĐIỀU KIỆN ÁP DỤNG.", DEFAULT_DISCLAIMERS)).toBe(true);
    expect(checkVersion(disclaimer, target({ assetId: null, body: "Lãi 6,5%", note: "Dieu kien ap dung" })).outcome).toBe("pass");
    expect(checkVersion(disclaimer, target({ assetId: null, body: "Mở tài khoản ngay" })).outcome).toBe("pass");
  });

  it("is written by the sandbox translator from the rule's words", () => {
    const t = sandboxTranslate('Có con số lãi suất thì phải có disclaimer "Điều kiện áp dụng"', []);
    expect(t.subtype).toBe("banned_claims");
    expect(t.checks).toEqual([{ kind: "figures_disclaimer", label: "A figure carries its disclaimer", disclaimers: ["Điều kiện áp dụng"] }]);
    expect(CheckSchema.safeParse(t.checks[0]).success).toBe(true);
  });
});

describe("palette, typeface and safe area are measured before any vision model", () => {
  it("reads colours, fonts and boxes from a composed still", () => {
    const facts = measureSvg(still())!;
    expect(facts.width).toBe(1000);
    expect(facts.colors).toEqual(expect.arrayContaining(["#0a3d62", "#ffffff"]));
    expect(facts.fonts).toEqual(["inter"]);
    expect(facts.boxes.map((b) => b.kind)).toEqual(["text", "logo"]);
    expect(measureSvg("<png/>")).toBeNull();
  });

  it("finds colours off the palette, typefaces off the brand and boxes in the margin", () => {
    expect(offPalette(measureSvg(still())!, ["#0b3e63"])).toEqual([]);
    expect(offPalette(measureSvg(still({ fill: "#e74c3c" }))!, ["#0a3d62"])).toEqual(["#e74c3c"]);
    expect(offFonts(measureSvg(still({ font: "Comic Sans MS" }))!, ["Inter"])).toEqual(["comic sans ms"]);
    expect(outsideSafeArea(measureSvg(still())!, 0.06)).toEqual([]);
    expect(outsideSafeArea(measureSvg(still({ x: 10, logoX: 900 }))!, 0.06)).toEqual(['"Lãi suất ưu đãi"', "the logo"]);
  });

  it("decides on the measurement and skips the vision model when it fails", () => {
    const palette = rule(
      [
        { kind: "palette_match", label: "Palette", colors: ["#0a3d62"] },
        { kind: "image", label: "Only the brand palette", question: "Only the palette?" },
      ],
      { subtype: "palette" },
    );
    const off = target({ facts: measureSvg(still({ fill: "#e74c3c" })) });
    expect(needsVision(palette, off)).toBe(false);
    expect(checkVersion(palette, off)).toEqual({ outcome: "block", detail: "off the palette: #e74c3c" });
    const on = target({ facts: measureSvg(still()) });
    expect(needsVision(palette, on)).toBe(true);
    expect(checkVersion(palette, on).outcome).toBe("unchecked");
    expect(checkVersion(palette, on, [{ ruleId: "r-1", versionId: "v-1", outcome: "pass", detail: null }]).outcome).toBe("pass");
  });

  it("blocks a typeface and a box in the margin without asking any model", () => {
    const fonts = rule([{ kind: "fonts_only", label: "Only Inter", fonts: ["Inter"] }], { subtype: "type" });
    expect(checkVersion(fonts, target({ facts: measureSvg(still({ font: "Arial" })) }))).toEqual({ outcome: "block", detail: "typeface not of the brand: arial" });
    const margin = rule([{ kind: "safe_margin", label: "6% margin", marginShare: 0.06 }], { subtype: "safe_area" });
    expect(checkVersion(margin, target({ facts: measureSvg(still({ x: 10 })) })).detail).toBe('outside the safe area: "Lãi suất ưu đãi"');
    expect(checkVersion(margin, target({ facts: measureSvg(still()) })).outcome).toBe("pass");
    expect(checkVersion(margin, target({ facts: null }))).toEqual({ outcome: "unchecked", detail: "the image could not be measured" });
  });

  it("gets measured checks from the sandbox translator, ahead of the image question", () => {
    expect(sandboxTranslate("Chỉ dùng màu #0A3D62 và #F5B700", []).checks.map((c) => c.kind)).toEqual(["palette_match", "image"]);
    const type = sandboxTranslate('Chỉ dùng font "Inter" cho mọi chữ', []);
    expect(type.checks[0]).toMatchObject({ kind: "fonts_only", fonts: ["Inter"] });
    const safe = sandboxTranslate("Giữ vùng an toàn 8% quanh mép", []);
    expect(safe.checks[0]).toMatchObject({ kind: "safe_margin", marginShare: 0.08 });
    expect(safe.checks.map((c) => c.kind)).toEqual(["safe_margin", "image"]);
  });
});

describe("the angle's approval is a step of its own", () => {
  const scored = (score: number, payload: Record<string, unknown> = { version: 1 }) => ({ score, payload });
  const by = { memberId: "m-cd", name: "Lan Pham" };

  it("may be signed by a Creative Director or the CMO only", () => {
    expect(maySignAngle("creative_director")).toBe(true);
    expect(maySignAngle("cmo")).toBe(true);
    expect(maySignAngle("team_lead")).toBe(false);
    expect(angleApprovalRefusal(angleStateOf(scored(30)), "member")?.status).toBe(403);
  });

  it("is refused with 423 under 28/35 or before a score, and 409 once approved", () => {
    expect(angleApprovalRefusal(angleStateOf(null), "creative_director")?.status).toBe(423);
    expect(angleApprovalRefusal(angleStateOf(scored(27)), "creative_director")).toMatchObject({ status: 423, error: expect.stringContaining("27/35") });
    const state = angleStateOf(scored(30));
    expect(angleApprovalRefusal(state, "creative_director")).toBeNull();
    const approval = approveAngle(state, by, new Date("2026-12-01T09:00:00Z"));
    expect(approval).toEqual({ memberId: "m-cd", name: "Lan Pham", at: "2026-12-01T09:00:00.000Z", version: 1, total: 30 });
    const approved = angleStateOf(scored(30, { version: 1, approval }));
    expect(approved.approved).toBe(true);
    expect(angleApprovalRefusal(approved, "cmo")?.status).toBe(409);
  });

  it("keeps Translate and Execute locked with 423 until the angle passes and is approved", () => {
    expect(gateOf("translate", 31, false)).toEqual({ locked: true, reason: "the angle at 31/35 waits for a Creative Director's approval" });
    expect(gateOf("execute", 27, true).locked).toBe(true);
    expect(gateOf("execute", null, true).locked).toBe(true);
    expect(gateOf("translate", 31, true)).toEqual({ locked: false });
    expect(gateOf("angle", null, false)).toEqual({ locked: false });
  });

  it("covers one version at one total: a changed angle or a new score needs approval again", () => {
    const approval = approveAngle(angleStateOf(scored(30)), by);
    const before = { hook: "A", version: 1, approval };
    expect(nextAnglePayload(before, { hook: "A", version: 9, approval: { forged: true } })).toEqual({ hook: "A", version: 1, approval });
    const changed = nextAnglePayload(before, { hook: "B" });
    expect(changed.version).toBe(2);
    expect(angleStateOf({ score: 30, payload: changed }).approved).toBe(false);
    expect(angleStateOf({ score: 32, payload: before }).approved).toBe(false);
    expect(nextAnglePayload(null, { hook: "A" })).toEqual({ hook: "A", version: 1 });
  });

  it("fails the angle gate of the review while it is not approved", () => {
    const gate = (angleApproved: boolean) => runGates({ ...ready, angleTotal: 30, angleApproved }).find((g) => g.key === "angle")!;
    expect(gate(false)).toMatchObject({ passed: false, detail: "30/35, not approved" });
    expect(gate(true).passed).toBe(true);
  });

  it("answers 423 on a Translate save while the angle at the mark is not approved", async () => {
    Object.assign(server, { total: 31, approved: false, saved: 0 });
    const { PUT } = await import("@/app/api/campaigns/[id]/steps/[step]/route");
    const save = () => PUT(new Request("https://app.test/x", { method: "PUT", body: JSON.stringify({ payload: { notes: "x" } }) }), { params: Promise.resolve({ id: "c1", step: "translate" }) });
    const res = await save();
    expect(res.status).toBe(423);
    expect((await res.json()).error).toContain("waits for a Creative Director's approval");
    server.total = 27;
    server.approved = true;
    expect((await save()).status).toBe(423);
    expect(server.saved).toBe(0);
  });

  it("refuses the approval route under the mark with 423 and to a member with 403", async () => {
    const { POST } = await import("@/app/api/campaigns/[id]/angle/approve/route");
    const approve = () => POST(new Request("https://app.test/x", { method: "POST", body: "{}" }), { params: Promise.resolve({ id: "c1" }) });
    Object.assign(server, { role: "creative_director", total: 26, approved: false });
    expect((await approve()).status).toBe(423);
    Object.assign(server, { role: "member", total: 31 });
    expect((await approve()).status).toBe(403);
    Object.assign(server, { role: "cmo", total: 31, approved: true });
    expect((await approve()).status).toBe(409);
  });

  it("waits in the thread for the person who may sign it", () => {
    const w = waitingOf({ state: null, angleTotal: 30, step: "translate", signoff: null, angle: { approved: false, version: 2, canSign: true } });
    expect(w).toEqual([{ kind: "angle_approval", total: 30, version: 2, canSign: true }]);
    expect(waitingOf({ state: null, angleTotal: 30, step: "translate", signoff: null, angle: { approved: true, version: 2, canSign: true } })).toEqual([]);
  });
});

function memStore(state: CrewState, internal: CrewInternal) {
  let rec: ThreadRecord<CrewState, CrewInternal> = { id: "thread-1", seq: 0, state, internal };
  const store: ThreadStore<CrewState, CrewInternal> = {
    async read() {
      return structuredClone(rec);
    },
    async write(fn) {
      await Promise.resolve();
      const change = fn(structuredClone(rec));
      const events = eventsOf(rec.state, change.state, change.events);
      rec = { id: rec.id, seq: rec.seq + events.length, state: change.state ?? rec.state, internal: change.internal ?? rec.internal };
      return change.result;
    },
  };
  return { store, state: () => rec.state };
}

function crewSetup(opts: { angle?: number; approved?: boolean } = {}) {
  const runs = new Map<number, { task: number; state: string; output: string | null }>();
  const dispatched: string[] = [];
  let next = 1;
  const hub = async (path: string, init: RequestInit): Promise<Response> => {
    const method = init.method ?? "GET";
    const body = typeof init.body === "string" && init.body ? JSON.parse(init.body) : undefined;
    const p = "/v1/projects/lumen-studio";
    if (method === "POST" && path === `${p}/dlp/inspect`) return Response.json({ mode: "redact", blocked: false, text: body.text, findings: [] });
    if (method === "POST" && path === `${p}/task-runs`) {
      const id = next++;
      runs.set(id, { task: 800 + id, state: "running", output: null });
      dispatched.push(body.input.task);
      return Response.json({ task_id: 800 + id, run_id: id, attempt: 1, state: "queued", output: null });
    }
    let m = path.match(/\/runs\/(\d+)\/events\?after=(\d+)$/);
    if (m) {
      const run = runs.get(Number(m[1]))!;
      const events =
        run.state === "done" && Number(m[2]) === 0
          ? [
              { seq: 1, at: "2026-12-01T10:01:00Z", kind: "agent_message_chunk", body: { content: { type: "text", text: "done" } } },
              { seq: 2, at: "2026-12-01T10:01:30Z", kind: "state", body: { from: "running", to: "done" } },
            ]
          : [];
      return Response.json({ run_id: Number(m[1]), state: run.state, last_seq: run.state === "done" ? 2 : 0, events, more: false });
    }
    m = path.match(/\/task-runs\/(\d+)$/);
    if (m) {
      const [id, run] = [...runs.entries()].find(([, r]) => r.task === Number(m![1]))!;
      return Response.json({ task_id: run.task, run_id: id, attempt: 1, state: run.state, output: run.output });
    }
    if (/\/runs\/\d+\/tool-stats$/.test(path)) return Response.json({ tools: [] });
    m = path.match(/\/runs\/(\d+)$/);
    if (m) return Response.json({ id: Number(m[1]), state: runs.get(Number(m[1]))!.state, usage: null, spend: null });
    return Response.json({ error: "no route" }, { status: 404 });
  };
  const facts: CampaignFacts = {
    angleTotal: async () => opts.angle ?? 31,
    angleApproved: async () => opts.approved ?? true,
    brief: async () => "Context: spring launch.",
    brain: async () => ({ banned: [], standards: [] }),
    gates: async (): Promise<GateResult[]> => GATES.map((g) => ({ key: g.key, label: g.label, passed: true, detail: "ok" })),
  };
  const crew = crewOf({ slug: "lumen", name: "Lumen" });
  const mem = memStore(initialCrewState({ id: "c-1", title: "Spring", sop: "key-visual" }, crew), initialCrewInternal());
  let n = 0;
  const runtime = new CrewRuntime({ store: mem.store, hub, project: "lumen-studio", crew, facts, now: () => 1_700_000_000_000, newRunId: () => `run-${++n}` });
  const finishAll = async () => {
    for (const r of runs.values()) if (r.state === "running") Object.assign(r, { state: "done", output: "done" });
    await runtime.sync();
  };
  return { runtime, mem, dispatched, finishAll };
}

describe("ask before acting", () => {
  it("stops the crew for a confirmation before each model call", async () => {
    const t = crewSetup();
    expect(await t.runtime.setAskFirst(true)).toEqual({ askFirst: true });
    await t.runtime.start();
    let s = t.mem.state();
    expect(t.dispatched).toEqual([]);
    expect(s.crew.status).toBe("waiting");
    expect(s.tasks.brief!.blocked).toMatchObject({ reason: "confirm_spend" });
    expect(s.interrupts).toEqual([expect.objectContaining({ reason: "confirm_spend", message: expect.stringContaining("confirm to go on") })]);

    await t.runtime.start({ resume: s.interrupts.map((i) => ({ interruptId: i.id, status: "resolved" as const })) });
    expect(t.dispatched).toEqual(["brief"]);
    expect(t.mem.state().tasks.brief!.confirmed).toBe(false);

    await t.finishAll();
    s = t.mem.state();
    expect(s.crew.status).toBe("waiting");
    expect(t.dispatched).toEqual(["brief"]);
    expect(s.interrupts.length).toBeGreaterThan(0);
    expect(s.interrupts.every((i) => i.reason === "confirm_spend")).toBe(true);
  });

  it("asks again after a stop, and dispatches freely once turned off", async () => {
    const t = crewSetup();
    await t.runtime.setAskFirst(true);
    await t.runtime.start();
    const s = t.mem.state();
    await t.runtime.start({ resume: s.interrupts.map((i) => ({ interruptId: i.id, status: "cancelled" as const })) });
    expect(t.mem.state().crew.status).toBe("stopped");
    expect(t.dispatched).toEqual([]);
    await t.runtime.setAskFirst(false);
    await t.runtime.resume();
    expect(t.dispatched).toEqual(["brief"]);
  });
});

describe("the crew honours the angle's approval", () => {
  it("holds production while an angle at the mark is not approved", async () => {
    const t = crewSetup({ angle: 31, approved: false });
    await t.runtime.start();
    for (let i = 0; i < 5 && t.mem.state().crew.status === "running"; i++) await t.finishAll();
    const s = t.mem.state();
    expect(s.tasks["key-message"]!.blocked).toEqual({ reason: "angle_gate", message: "the angle at 31/35 waits for a Creative Director's approval" });
    expect(s.gates.angle).toEqual({ total: 31, passed: false });
    expect(t.dispatched).not.toContain("key-message");
  });
});
