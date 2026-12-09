import path from "node:path";
import { describe, expect, it } from "vitest";
import { loadPreset } from "@/lib/presets/loader";
import { SOP_KEYS } from "@/lib/create/flow";

const DIACRITIC = /[ăâđêôơưạảấầẩẫậắằẳẵặẹẻẽếềểễệịọỏốồổỗộớờởỡợụủứừửữự]/;
const BRANDS = ["msb", "tnex", "rox"];
const SEVEN = SOP_KEYS.filter((k) => k !== "imc-plan");

describe("Vietnamese P.O.P library of the popplife-msb preset", () => {
  it("has 300 Vietnamese templates, each of a brand, covering the seven SOPs for each of the three brands", async () => {
    const preset = await loadPreset(path.resolve("presets/popplife-msb"));
    const vi = preset.prompts.filter((p) => p.brand && BRANDS.includes(p.brand) && DIACRITIC.test(p.promptDetail));
    expect(vi.length).toBeGreaterThanOrEqual(300);
    for (const brand of BRANDS) for (const sop of SEVEN) expect(vi.filter((p) => p.brand === brand && p.sop === sop).length, `${brand} ${sop}`).toBeGreaterThanOrEqual(10);
  });

  it("writes each template on its own: no two share a prompt detail, and each names its brand's banned terms", async () => {
    const preset = await loadPreset(path.resolve("presets/popplife-msb"));
    const vi = preset.prompts.filter((p) => p.brand);
    expect(new Set(vi.map((p) => p.promptDetail)).size).toBe(vi.length);
    expect(new Set(vi.map((p) => p.purpose)).size).toBe(vi.length);
    for (const p of vi) {
      const brand = preset.brands.find((b) => b.slug === p.brand)!;
      expect(p.promptDetail).toContain(brand.bannedTerms[0]!.term);
    }
  });

  it("puts the colour palette and the typeface in layer 2 of every brand, and layer 4 points back to them", async () => {
    const preset = await loadPreset(path.resolve("presets/popplife-msb"));
    for (const brand of preset.brands) {
      const l2 = brand.layers.find((l) => l.layer === 2)!.body;
      expect(l2.match(/#[0-9A-Fa-f]{6}\b/g)?.length ?? 0).toBeGreaterThanOrEqual(3);
      expect(l2).toMatch(/Phông chữ khóa: /);
      expect(brand.layers.find((l) => l.layer === 4)!.body).toContain("giá trị khóa ở tầng 2");
    }
  });
});
