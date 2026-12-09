import { describe, expect, it } from "vitest";
import { checkBrain } from "@/lib/brain/check";
import { PASS_MARK } from "@/lib/create/flow";
import { allPassed, DEFAULT_GATES, type GateInput, GATES, runGates } from "@/lib/review/gates";
import { sign, signoffState } from "@/lib/review/signoff";
import {
  DRY_RUN_SIZE,
  dryRun,
  evaluateRules,
  kindOf,
  nextStatus,
  parseTranslation,
  ruleRefusal,
  sandboxTranslate,
  translationPrompt,
  type BrandRule,
} from "@/lib/rules/model";

// Brand locks and rules before and after they bind: Brand Guardian's translation of plain words (Vietnamese too),
// the dry run on the latest versions, the Creative Director's approval, and the review's banned gate that names the
// rule a version breaks so the sign-off refuses it.

const claims: BrandRule = {
  id: "rule-claims",
  kind: "claim",
  subtype: "banned_claims",
  title: "Không hứa lãi suất",
  text: "Không bao giờ dùng câu “lãi suất 0% trọn đời”",
  scope: ["all"],
  onViolation: "block",
  status: "active",
  checks: [{ kind: "phrases_absent", label: "No banned claim", phrases: ["lãi suất 0% trọn đời", "cam kết hoàn tiền"] }],
  assetIds: [],
};

const version = (i: number, body: string | null, format = "social") => ({ id: `v-${i}`, campaign: "Lumen Tet", campaignId: "c-1", format, version: i, body, note: null, assetId: null });

describe("Brand Guardian's translation", () => {
  it("reads a Vietnamese banned claim with its quoted phrases and its scope", () => {
    const t = sandboxTranslate("Không bao giờ hứa “lãi suất 0% trọn đời” hay “cam kết hoàn tiền” trên social", []);
    expect(t).toMatchObject({ subtype: "banned_claims", scope: ["social"], onViolation: "block", checks: [{ kind: "phrases_absent", phrases: ["lãi suất 0% trọn đời", "cam kết hoàn tiền"] }] });
    expect(kindOf(t.subtype)).toBe("claim");
  });

  it("locks a logo with its asset kept out of every call and an image check", () => {
    const t = sandboxTranslate("Khoá logo Northwind: chỉ dùng file gốc, không đổi màu, không kéo giãn", ["asset-1"]);
    expect(t.subtype).toBe("logo");
    expect(t.checks.map((c) => c.kind)).toEqual(["kept_out", "image"]);
    expect(kindOf(t.subtype)).toBe("lock");
  });

  it("reads a palette, a safe area, a warning and English words", () => {
    expect(sandboxTranslate("Chỉ dùng bảng màu #0B3D91 và #F2B705", []).checks.find((c) => c.kind === "image")).toMatchObject({ kind: "image", label: "Only the palette #0B3D91, #F2B705" });
    expect(sandboxTranslate("Chữ và logo cách mép vùng an toàn 64 px trên kv", []).subtype).toBe("safe_area");
    expect(sandboxTranslate('Warn when a post says "best rate in town"', []).onViolation).toBe("warn");
    expect(sandboxTranslate("Only the brand typeface Lumen Sans on every format", []).subtype).toBe("type");
  });

  it("parses the last translation of a hub run's output and ignores what is not one", () => {
    const out = [
      "Tôi đã đọc quy tắc.",
      '{"note": "draft"}',
      '```json\n{"subtype":"banned_claims","title":"Không hứa lãi suất","scope":["all"],"onViolation":"block","checks":[{"kind":"phrases_absent","label":"Không có cam kết cấm","phrases":["lãi suất 0%"]}]}\n```',
    ].join("\n");
    expect(parseTranslation(out)).toMatchObject({ subtype: "banned_claims", checks: [{ label: "Không có cam kết cấm" }] });
    expect(parseTranslation('{"subtype":"nope"}')).toBeNull();
    expect(parseTranslation(null)).toBeNull();
  });

  it("gives the run the words as written and the attached assets", () => {
    const p = translationPrompt("Khoá logo Northwind", [{ id: "asset-1", name: "northwind-logo.svg" }]);
    expect(p).toContain("Khoá logo Northwind");
    expect(p).toContain("- asset-1 northwind-logo.svg");
  });
});

describe("the dry run", () => {
  it("reads the 20 latest versions and counts what would block", () => {
    const versions = Array.from({ length: 25 }, (_, i) => version(i, i === 3 || i === 7 ? "Lai suat 0% tron doi cho moi khach" : "Mở tài khoản trong 5 phút"));
    const d = dryRun(claims, versions, [], new Date("2026-11-20T00:00:00Z"));
    expect(d.items).toHaveLength(DRY_RUN_SIZE);
    expect(d).toMatchObject({ pass: 18, block: 2, warn: 0 });
    expect(d.items.find((i) => i.versionId === "v-3")).toMatchObject({ outcome: "block", detail: '"lãi suất 0% trọn đời" x1' });
  });

  it("passes a version out of the rule's scope", () => {
    const d = dryRun({ ...claims, scope: ["pr"] }, [version(1, "lãi suất 0% trọn đời", "kv")]);
    expect(d.items[0]).toMatchObject({ outcome: "pass", detail: "out of scope" });
  });
});

describe("the Creative Director's approval", () => {
  it("lets anyone send a draft and only a Creative Director make it bind", () => {
    expect(ruleRefusal({ status: "draft" }, "send", "member")).toBeNull();
    expect(ruleRefusal({ status: "draft" }, "send", "viewer")).toMatch(/viewer/);
    expect(ruleRefusal({ status: "pending" }, "approve", "team_lead")).toBe("only a Creative Director approves a lock or a rule");
    expect(ruleRefusal({ status: "pending" }, "approve", "creative_director")).toBeNull();
    expect(ruleRefusal({ status: "pending" }, "approve", "cmo")).toBeNull();
    expect(ruleRefusal({ status: "draft" }, "approve", "creative_director")).toMatch(/sent for approval/);
    expect(ruleRefusal({ status: "active" }, "retire", "creative_director")).toBeNull();
    expect(ruleRefusal({ status: "active" }, "edit", "member")).toMatch(/cannot be edited/);
    expect([nextStatus("send"), nextStatus("approve"), nextStatus("reject"), nextStatus("edit")]).toEqual(["pending", "active", "rejected", "translating"]);
  });

  it("binds nothing before the approval", () => {
    const heads = [version(1, "lãi suất 0% trọn đời")];
    expect(evaluateRules([{ ...claims, status: "pending" }], heads)).toEqual([]);
    expect(evaluateRules([{ ...claims, status: "draft" }], heads)).toEqual([]);
    expect(evaluateRules([claims], heads)).toHaveLength(1);
  });
});

describe("the review names the rule", () => {
  const clean = "Mở tài khoản Lumen trong 5 phút.";
  const ready: GateInput = {
    filledSteps: ["context", "research", "empathy"],
    angleTotal: PASS_MARK,
    brain: checkBrain(clean, { banned: [], standards: [] }),
    dlp: { mode: "block", blocked: false, text: clean, findings: [] },
    formatsNeeded: ["social"],
    formatsDelivered: ["social"],
    openPins: 0,
  };

  it("fails the banned gate on a block rule and adds no gate of its own", () => {
    const violations = evaluateRules([claims], [version(1, "Lãi suất 0% trọn đời!")]);
    const gates = runGates({ ...ready, brandViolations: violations });
    expect(gates).toHaveLength(DEFAULT_GATES.length);
    expect(GATES).toHaveLength(7);
    const banned = gates.find((g) => g.key === "banned")!;
    expect(banned.passed).toBe(false);
    expect(banned.detail).toBe('rule "Không hứa lãi suất" on the social: "lãi suất 0% trọn đời" x1');
    expect(allPassed(gates)).toBe(false);
  });

  it("lists a warning without failing the gate", () => {
    const violations = evaluateRules([{ ...claims, onViolation: "warn" }], [version(1, "lãi suất 0% trọn đời")]);
    const gates = runGates({ ...ready, brandViolations: violations });
    expect(gates.find((g) => g.key === "banned")).toMatchObject({ passed: true, detail: expect.stringMatching(/^warning, rule "Không hứa lãi suất"/) });
    expect(allPassed(gates)).toBe(true);
  });

  it("refuses the sign-off of a violating version and says which rule", () => {
    const gates = runGates({ ...ready, brandViolations: evaluateRules([claims], [version(1, "lãi suất 0% trọn đời")]) });
    const failing = gates.filter((g) => !g.passed);
    const r = sign(signoffState([], ["v-1"]), { id: "m-1", role: "cmo" }, "approved", ["v-1"], allPassed(gates), null, failing);
    expect(r).toMatchObject({ ok: false, status: 409 });
    expect(!r.ok && r.error).toBe('the gates must pass before an approval: No banned term (rule "Không hứa lãi suất" on the social: "lãi suất 0% trọn đời" x1)');
  });
});
