import { mkdtemp, mkdir, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { describe, expect, it } from "vitest";
import { loadPreset } from "@/lib/presets/loader";

const layers = [1, 2, 3, 4, 5].map((n) => ({ layer: n, title: `L${n}`, body: `body ${n}` }));

async function make(files: Record<string, unknown>): Promise<string> {
  const dir = await mkdtemp(path.join(tmpdir(), "preset-"));
  for (const [name, data] of Object.entries(files)) {
    await mkdir(path.dirname(path.join(dir, name)), { recursive: true });
    await writeFile(path.join(dir, name), JSON.stringify(data));
  }
  return dir;
}

const manifest = { id: "demo", name: "Demo", version: "1" };
const brand = (slug: string) => ({ slug, name: slug, layers, bannedTerms: [{ term: "free money" }] });

describe("preset loader", () => {
  it("loads brands, teams and prompts from a directory", async () => {
    const dir = await make({
      "preset.json": manifest,
      "brands/a.json": brand("a"),
      "brands/b.json": brand("b"),
      "teams.json": [{ slug: "copy", name: "Copy" }],
      "pop-prompts/x.json": [{ slug: "p1", team: "copy", purpose: "p", organizationContext: "o", promptDetail: "d" }],
    });
    const preset = await loadPreset(dir);
    expect(preset.brands.map((b) => b.slug)).toEqual(["a", "b"]);
    expect(preset.prompts[0]).toMatchObject({ slug: "p1", version: 1 });
  });

  it("refuses a brand without its five layers", async () => {
    const dir = await make({ "preset.json": manifest, "brands/a.json": { ...brand("a"), layers: layers.slice(0, 4) } });
    await expect(loadPreset(dir)).rejects.toThrow(/brands\/a\.json/);
  });

  it("refuses a preset with no brand, and a prompt that names an unknown team or brand", async () => {
    await expect(loadPreset(await make({ "preset.json": manifest }))).rejects.toThrow(/at least one brand/);
    const base = { "preset.json": manifest, "brands/a.json": brand("a") };
    const p = { slug: "p1", purpose: "p", organizationContext: "o", promptDetail: "d" };
    await expect(loadPreset(await make({ ...base, "pop-prompts/x.json": [{ ...p, team: "ghost" }] }))).rejects.toThrow(/unknown team/);
    await expect(loadPreset(await make({ ...base, "pop-prompts/x.json": [{ ...p, brand: "ghost" }] }))).rejects.toThrow(/unknown brand/);
  });

  it("refuses the same prompt version twice", async () => {
    const p = { slug: "p1", purpose: "p", organizationContext: "o", promptDetail: "d" };
    const dir = await make({ "preset.json": manifest, "brands/a.json": brand("a"), "pop-prompts/x.json": [p, p] });
    await expect(loadPreset(dir)).rejects.toThrow(/twice/);
  });

  it("loads the bundled preset: 3 brands, 9 teams, 5 layers each", async () => {
    const preset = await loadPreset(path.resolve("presets/popplife-msb"));
    expect(preset.brands).toHaveLength(3);
    expect(preset.teams).toHaveLength(9);
    for (const b of preset.brands) expect(b.layers).toHaveLength(5);
    expect(preset.prompts.length).toBeGreaterThan(0);
  });

  it("bundles a library of 300 and more templates, leadership standards and outsourcing costs", async () => {
    const preset = await loadPreset(path.resolve("presets/popplife-msb"));
    expect(new Set(preset.prompts.map((p) => p.slug)).size).toBeGreaterThanOrEqual(300);
    for (const b of preset.brands) expect(b.standards.length).toBeGreaterThan(0);
    expect(Object.keys(preset.costs?.perFormat ?? {})).toEqual(expect.arrayContaining(["kv", "social", "storyboard", "pr"]));
  });
});
