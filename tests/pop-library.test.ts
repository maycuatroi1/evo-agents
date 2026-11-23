import { describe, expect, it } from "vitest";
import { composePop, historyOf, latestVersions, nextPopVersion, PAGE_SIZE, PopInput, reuseRate, searchLibrary, type PopTemplate } from "@/lib/pop/library";

const SOPS = ["new_campaign", "always_on", "product_launch"];
const TEAMS = ["copy", "design", "social", "video"];

function library(): PopTemplate[] {
  const all: PopTemplate[] = [];
  for (let i = 0; i < 320; i++) {
    all.push({
      id: `id-${i}`,
      slug: `template-${String(i).padStart(3, "0")}`,
      version: 1,
      sop: SOPS[i % SOPS.length]!,
      teamSlug: TEAMS[i % TEAMS.length]!,
      purpose: i === 7 ? "Draft the key visual headline for the café opening" : `Purpose ${i}`,
      organizationContext: "Lumen retail bank",
      promptDetail: `Detail ${i}`,
      reuseCount: i % 10,
    });
  }
  // A second version of template-007: the library shows it, and reuse of both versions adds up.
  all.push({ ...all[7]!, id: "id-7b", version: 2, promptDetail: "Detail 7, tightened", reuseCount: 4 });
  return all;
}

describe("P.O.P library", () => {
  it("shows the latest version of each slug with its reuse summed", () => {
    const latest = latestVersions(library());
    expect(latest).toHaveLength(320);
    const t7 = latest.find((t) => t.slug === "template-007")!;
    expect([t7.version, t7.versions, t7.totalReuse]).toEqual([2, 2, 11]);
  });

  it("searches folded words, every one of them, and filters by SOP and team", () => {
    const all = library();
    expect(searchLibrary(all, { q: "CAFE headline" }).items.map((t) => t.slug)).toEqual(["template-007"]);
    expect(searchLibrary(all, { q: "cafe missing" }).total).toBe(0);
    const bySop = searchLibrary(all, { sop: "always_on", team: "video" });
    expect(bySop.items.every((t) => t.sop === "always_on" && t.teamSlug === "video")).toBe(true);
    expect(bySop.total).toBe(library().filter((t) => t.version === 1 && t.sop === "always_on" && t.teamSlug === "video").length);
    expect(bySop.total).toBeGreaterThan(0);
  });

  it("pages a library of 300 and more, the most reused first", () => {
    const all = library();
    const first = searchLibrary(all, {});
    expect([first.total, first.pages, first.items.length]).toEqual([320, Math.ceil(320 / PAGE_SIZE), PAGE_SIZE]);
    expect(first.items[0]!.slug).toBe("template-007");
    const reuse = first.items.map((t) => t.totalReuse);
    expect(reuse).toEqual([...reuse].sort((a, b) => b - a));
    const last = searchLibrary(all, { page: 99 });
    expect([last.page, last.items.length]).toEqual([last.pages, 320 % PAGE_SIZE || PAGE_SIZE]);
  });

  it("versions a template: an edit writes the next version, history newest first", () => {
    const all = library();
    expect(nextPopVersion(all, "template-007")).toBe(3);
    expect(nextPopVersion(all, "brand-new")).toBe(1);
    expect(historyOf(all, "template-007").map((t) => t.version)).toEqual([2, 1]);
  });

  it("validates the three parts and composes them in P.O.P order", () => {
    expect(PopInput.safeParse({ slug: "Bad Slug", purpose: "p", organizationContext: "o", promptDetail: "d" }).success).toBe(false);
    expect(composePop({ purpose: "P", organizationContext: "O", promptDetail: "D" })).toBe("Purpose: P\n\nOrganization context: O\n\nPrompt detail: D");
  });

  it("counts the share of campaigns that reused a template", () => {
    expect(reuseRate(["a", "b", "c", "d"], [{ campaignId: "a" }, { campaignId: "a" }, { campaignId: "c" }, { campaignId: null }])).toBe(0.5);
    expect(reuseRate([], [])).toBeNull();
  });
});
