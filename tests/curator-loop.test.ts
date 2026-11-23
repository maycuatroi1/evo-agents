import { describe, expect, it } from "vitest";
import type { Brain } from "@/lib/brain/document";
import { brainWithUpdate, templateUpdates } from "@/lib/curator/apply";
import { clusterSignals, CURATOR_STEPS, parseVerdict, proposeUpdate, refusal, replayTask, sandboxReplay, type Signal } from "@/lib/curator/loop";
import { latestVersions, type PopTemplate } from "@/lib/pop/library";

const banned = [{ term: "best bank", reason: "superlative" }];
const sig = (id: string, text: string, source: Signal["source"] = "pin"): Signal => ({ source, id, campaignId: "c1", versionId: `v-${id}`, text });

const signals: Signal[] = [
  sig("p1", 'Drop "zero fees forever", legal will not sign it'),
  sig("p2", "Again “zero fees forever” in the subline", "return"),
  sig("p3", "This says best bank again"),
  sig("p4", "Best bank in the footer too", "return"),
  sig("p5", "The disclaimer typography is too small"),
  sig("p6", "Disclaimer missing on the social cut"),
  sig("p7", "Lovely colours"),
];

const templates: PopTemplate[] = ["kv-headline", "social-caption", "storyboard-beat"].map((slug, i) => ({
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

describe("the Curator's four steps", () => {
  it("are capture, cluster, replay, approve", () => {
    expect(CURATOR_STEPS.map((s) => s.key)).toEqual(["capture", "cluster", "replay", "approve"]);
  });

  it("step 2 groups what repeats: quoted phrases, known banned terms and shared topics", () => {
    const patterns = clusterSignals(signals, banned);
    expect(patterns.map((p) => [p.key, p.count])).toEqual([
      ["banned:best bank", 2],
      ["phrase:zero fees forever", 2],
      ["topic:disclaimer", 2],
    ]);
    expect(patterns.flatMap((p) => p.signalIds)).not.toContain("p7");
  });

  it("step 2 proposes banned terms, review lines and template appendices", () => {
    const proposal = proposeUpdate(clusterSignals(signals, banned), latestVersions(templates), 2);
    expect(proposal.addBanned).toEqual([{ term: "zero fees forever", reason: "returned 2 times in review" }]);
    expect(proposal.leadershipLines).toHaveLength(3);
    expect(proposal.prompts.map((p) => p.slug)).toEqual(["kv-headline", "social-caption"]);
  });

  it("step 3 replays the update on the returned work: the sandbox counts what each arm catches", () => {
    const patterns = clusterSignals(signals, banned);
    const proposal = proposeUpdate(patterns, latestVersions(templates));
    const testSet = [
      { versionId: "v1", text: "Zero fees forever with Lumen" },
      { versionId: "v2", text: "The best bank in town" },
      { versionId: "v3", text: "Open an account today" },
    ];
    expect(sandboxReplay(testSet, { banned, standards: [] }, proposal)).toEqual({ armA: 1, armB: 2, total: 3, won: true });
    const task = replayTask(patterns, proposal, testSet);
    expect(task).toContain("zero fees forever");
    expect(task).toContain('{"arm_a"');
  });

  it("step 3 reads a hub replay's verdict from its last JSON line", () => {
    expect(parseVerdict('notes\n{"arm_a": 1, "arm_b": 0, "total": 3}\nthen {"arm_a": 2, "arm_b": 5, "total": 6}')).toEqual({ armA: 2, armB: 5, total: 6, won: true });
    expect(parseVerdict("no verdict")).toBeNull();
    expect(parseVerdict('{"arm_a": -1, "arm_b": 0, "total": 1}')).toBeNull();
  });

  it("moves through the steps in order, and approves only a replayed update with a verdict", () => {
    const at = (step: "capture" | "cluster" | "replay", replay: null | { mode: "hub"; taskId: number; state: string; verdict: null } = null) =>
      ({ step, status: "open" as const, replay });
    expect(refusal(at("capture"), "cluster")).toBeNull();
    expect(refusal(at("capture"), "replay")).toBe("group the repeats first");
    expect(refusal(at("capture"), "approve")).toBe("replay the update first");
    expect(refusal(at("cluster"), "replay")).toBeNull();
    expect(refusal(at("replay", { mode: "hub", taskId: 9, state: "running", verdict: null }), "approve")).toBe("the replay has not reported yet");
    expect(refusal({ step: "replay", status: "open", replay: { mode: "sandbox", state: "done", verdict: { armA: 0, armB: 1, total: 1, won: true } } }, "approve")).toBeNull();
    expect(refusal({ step: "approve", status: "approved", replay: null }, "reject")).toBe("this cycle is approved");
    expect(refusal(at("cluster"), "reject")).toBeNull();
  });

  it("step 4 writes the update into the brain and the next template versions", () => {
    const brain: Brain = {
      name: "Lumen",
      layers: [1, 2, 3, 4, 5].map((layer) => ({ layer, title: `L${layer}`, body: `Body ${layer}` })),
      banned,
      standards: [],
    };
    const proposal = {
      addBanned: [{ term: "zero fees forever", reason: "returned" }, { term: "Best Bank", reason: "dup" }, { term: "a`b", reason: "x" }],
      leadershipLines: ["Check the disclaimer."],
      prompts: [{ slug: "kv-headline", fromVersion: 1, appendix: "Avoid: zero fees forever." }, { slug: "gone", fromVersion: 1, appendix: "x" }],
    };
    const next = brainWithUpdate(brain, proposal, "2026-11-23");
    expect(next.banned.map((b) => b.term)).toEqual(["best bank", "zero fees forever"]);
    expect(next.layers.find((l) => l.layer === 5)!.body).toBe("Body 5\n\nCurator, 2026-11-23:\n- Check the disclaimer.");
    const withV2 = [...templates, { ...templates[0]!, id: "t0b", version: 2, promptDetail: "Detail v2" }];
    expect(templateUpdates(withV2, proposal)).toEqual([
      expect.objectContaining({ slug: "kv-headline", version: 3, promptDetail: "Detail v2\n\nAvoid: zero fees forever." }),
    ]);
  });
});
