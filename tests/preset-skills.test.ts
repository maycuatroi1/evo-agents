import path from "node:path";
import { describe, expect, it } from "vitest";
import { loadPreset } from "@/lib/presets/loader";
import { review } from "@/lib/skills/compliance";
import { readEvals, readManifest } from "@/lib/skills/format";
import { afterEvals, skillRefusal } from "@/lib/skills/model";
import type { EvalRun } from "@/lib/skills/evals";

const preset = loadPreset(path.resolve("presets/popplife-msb"));

describe("the popplife-msb skills", () => {
  it("holds at least 30 Vietnamese skills pinned to marketingskills with its MIT licence", async () => {
    const { skills } = await preset;
    expect(skills!.items.length).toBeGreaterThanOrEqual(30);
    expect(skills!.source).toMatchObject({ license: "MIT", commit: expect.stringMatching(/^[0-9a-f]{40}$/) });
    for (const item of skills!.items) {
      const { manifest, problems } = readManifest(item.files);
      expect(problems, item.name).toEqual([]);
      expect(manifest.name).toBe(item.name);
      expect(manifest.description).toMatch(/[àáạảãâăđêôơư]/i);
      expect(item.files.find((f) => f.path === "LICENSE")?.content).toMatch(/^MIT License/);
      expect(readEvals(item.files).cases.length).toBeGreaterThanOrEqual(2);
    }
  });

  it("scores every skill at 0.8 or more in evals.json", async () => {
    const { skills } = await preset;
    for (const item of skills!.items) expect(skills!.scores[item.name], item.name).toBeGreaterThanOrEqual(0.8);
  });

  it("passes Compliance against the MSB brain without a block or a change", async () => {
    const { skills, brands } = await preset;
    const msb = brands.find((b) => b.slug === "msb")!;
    const ctx = { space: msb.name, brainDoc: "brand-brain-msb", banned: msb.bannedTerms, layers: msb.layers, locks: [] };
    for (const item of skills!.items) {
      const result = review(item.files, ctx);
      expect(result.blocked, item.name).toBe(false);
      expect(result.findings.filter((f) => f.kind === "changed"), item.name).toEqual([]);
    }
  });

  it("waits for a Creative Director after the evals, and a writer cannot turn it on", () => {
    const run: EvalRun = { state: "done", threshold: 0.8, grader: null, agent: "copywriter", cases: [], gradeTaskId: null, passed: 5, total: 5, score: 1, error: null, startedAt: "", finishedAt: "" };
    expect(afterEvals("install", run)).toBe("pending");
    const v = { id: "v", origin: "install" as const, status: "pending" as const, evals: run, compliance: { blocked: false }, diffReviewedAt: null };
    const skill = { status: "in_review" as const, liveVersionId: null };
    expect(skillRefusal(skill, v, "enable", "team_lead")).toMatch(/Creative Director/);
    expect(skillRefusal(skill, v, "approve", "team_lead")).toMatch(/Creative Director/);
    expect(skillRefusal(skill, v, "approve", "creative_director")).toBeNull();
  });
});
