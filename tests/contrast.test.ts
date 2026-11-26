import { describe, expect, it } from "vitest";
import { composite, contrast, parseColor, type Rgba } from "@/lib/design/contrast";
import { ACCENT, THEMES, TOKENS, themeCss, type Role, type Theme } from "@/lib/design/tokens";

// WCAG 2.2 AA from the token source itself: text 4.5:1 on every surface and tint it can sit on, graphics
// (agent shapes, focus ring, field borders) 3:1, each fill with its own text, the paper sheet, and the accent.

const TEXT = 4.5;
const GRAPHIC = 3;
const names = (role: Role) => Object.entries(TOKENS).filter(([, t]) => t.role === role).map(([n]) => n);
const color = (name: string, theme: Theme): Rgba => parseColor((TOKENS as Record<string, { dark: string; light: string }>)[name]![theme]);

/** Every opaque background of a theme: each surface, and each tint laid over each surface. */
function backgrounds(theme: Theme): [string, Rgba][] {
  const surfaces = names("surface").map((s) => [s, color(s, theme)] as [string, Rgba]);
  const tinted = names("tint").flatMap((t) => surfaces.map(([s, base]) => [`${t} over ${s}`, composite(color(t, theme), base)] as [string, Rgba]));
  return [...surfaces, ...tinted];
}

function failures(theme: Theme, fgs: string[], bgs: [string, Rgba][], min: number): string[] {
  return fgs.flatMap((fg) =>
    bgs.flatMap(([bg, rgb]) => {
      const r = contrast(color(fg, theme), rgb);
      return r < min ? [`${theme}: ${fg} on ${bg} is ${r.toFixed(2)}:1, needs ${min}:1`] : [];
    }),
  );
}

describe("contrast of the design tokens", () => {
  it("gives every token a value in both themes and in the generated CSS", () => {
    const css = themeCss();
    for (const [name, t] of Object.entries(TOKENS)) {
      for (const theme of THEMES) expect(() => parseColor(t[theme]), `${name} ${theme}`).not.toThrow();
      expect(css).toContain(`--${name}:${t.dark};`);
      expect(css).toContain(`--${name}:${t.light};`);
    }
    expect(names("text").length).toBeGreaterThan(0);
    expect(names("surface").length).toBeGreaterThan(0);
  });

  it.each(THEMES)("text tokens reach 4.5:1 on every surface and tint (%s)", (theme) => {
    expect(failures(theme, names("text"), backgrounds(theme), TEXT)).toEqual([]);
  });

  it.each(THEMES)("graphic tokens reach 3:1 on every surface and tint (%s)", (theme) => {
    expect(failures(theme, names("graphic"), backgrounds(theme), GRAPHIC)).toEqual([]);
  });

  it.each(THEMES)("text on a fill reaches 4.5:1 (%s)", (theme) => {
    const pairs = Object.entries(TOKENS).filter(([, t]) => t.role === "on");
    expect(pairs.length).toBeGreaterThan(0);
    for (const [name, t] of pairs) {
      const on = (t as { on: string }).on;
      expect(contrast(color(name, theme), color(on, theme)), `${theme}: ${name} on ${on}`).toBeGreaterThanOrEqual(TEXT);
    }
  });

  it.each(THEMES)("paper text reaches 4.5:1 on the artifact sheet (%s)", (theme) => {
    const sheet = names("paper-surface").map((s) => [s, color(s, theme)] as [string, Rgba]);
    expect(failures(theme, names("paper-text"), sheet, TEXT)).toEqual([]);
  });

  it("keeps the accent #CCFF4D with #101207 on it, above 4.5:1", () => {
    expect(ACCENT).toEqual({ fill: "#CCFF4D", text: "#101207" });
    expect(TOKENS.signal.light).toBe("#CCFF4D");
    expect(TOKENS["on-signal"].light).toBe("#101207");
    expect(contrast(parseColor(ACCENT.text), parseColor(ACCENT.fill))).toBeGreaterThanOrEqual(TEXT);
  });

  it("computes the WCAG reference values", () => {
    expect(contrast(parseColor("#000000"), parseColor("#FFFFFF"))).toBeCloseTo(21, 5);
    expect(contrast(parseColor("#777777"), parseColor("#FFFFFF"))).toBeCloseTo(4.48, 2);
    expect(composite(parseColor("rgba(255,255,255,0.5)"), parseColor("#000000")).r).toBeCloseTo(127.5, 5);
  });
});
