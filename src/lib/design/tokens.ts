// The colour tokens of the agentic design system, one source for both themes. The CSS custom properties the
// app reads are generated from this table (themeCss), and tests/contrast.test.ts checks every pair it implies.
// Values come from the approved mockups in designs/creative-agentic-workspace; the few tokens the mockups
// lack (field, bad-soft, on-bad) are set to keep WCAG 2.2 AA.

export const THEMES = ["dark", "light"] as const;
export type Theme = (typeof THEMES)[number];
export const DEFAULT_THEME: Theme = "dark";

/**
 * What a token is for, which decides the contrast it owes:
 * surface: a background text sits on; tint: a translucent or soft background over a surface;
 * text: text on any surface or tint, 4.5:1; graphic: icons, agent shapes, focus ring, field borders, 3:1;
 * fill: a solid background with its own `on` text colour; on: text on that fill, 4.5:1;
 * paper: the light artifact sheet (paper-surface, paper-text); line: decorative dividers, exempt.
 */
export type Role = "surface" | "tint" | "text" | "graphic" | "fill" | "on" | "paper-surface" | "paper-text" | "line";

export interface Token {
  role: Role;
  dark: string;
  light: string;
  /** For role "on": the fill token this text sits on. */
  on?: string;
}

export const TOKENS = {
  bg: { role: "surface", dark: "#0D0E11", light: "#EFEEE9" },
  panel: { role: "surface", dark: "#14161B", light: "#FFFFFF" },
  "panel-2": { role: "surface", dark: "#1B1E25", light: "#F6F5F1" },
  hover: { role: "surface", dark: "#22262E", light: "#E8E7E1" },
  /** The backdrop of a preview frame (the Video screen's stage). */
  stage: { role: "surface", dark: "#08090B", light: "#E4E2DC" },

  "signal-soft": { role: "tint", dark: "rgba(204,255,77,0.10)", light: "#EEF9CF" },
  "warn-soft": { role: "tint", dark: "rgba(255,181,71,0.10)", light: "#FCF1DF" },
  "bad-soft": { role: "tint", dark: "rgba(255,122,102,0.10)", light: "#FDECEA" },
  "ok-soft": { role: "tint", dark: "rgba(123,227,160,0.10)", light: "#E6F4EC" },

  ink: { role: "text", dark: "#F2F1EC", light: "#121317" },
  "ink-2": { role: "text", dark: "#BDBFC6", light: "#44464D" },
  "ink-3": { role: "text", dark: "#A3A7B1", light: "#5C5F67" },
  "signal-ink": { role: "text", dark: "#D8FF73", light: "#3B6300" },
  warn: { role: "text", dark: "#FFB547", light: "#8A5104" },
  ok: { role: "text", dark: "#7BE3A0", light: "#106B42" },
  bad: { role: "text", dark: "#FF7A66", light: "#B42318" },

  "a-lead": { role: "graphic", dark: "#CCFF4D", light: "#5C8A00" },
  "a-brand": { role: "graphic", dark: "#7CC4FF", light: "#1D6FD1" },
  "a-comp": { role: "graphic", dark: "#FF8A65", light: "#C2410C" },
  "a-copy": { role: "graphic", dark: "#F5D06B", light: "#996D00" },
  "a-visual": { role: "graphic", dark: "#C9A7FF", light: "#7A4FD6" },
  "a-prod": { role: "graphic", dark: "#6EE7C8", light: "#0B8466" },
  // The Curator, the crew agent that reviews the others, is drawn in ink: it has no colour of its own.
  "a-cur": { role: "graphic", dark: "#F2F1EC", light: "#121317" },
  focus: { role: "graphic", dark: "#CCFF4D", light: "#3B6300" },
  field: { role: "graphic", dark: "#80858F", light: "#84817A" },

  signal: { role: "fill", dark: "#CCFF4D", light: "#CCFF4D" },
  "on-signal": { role: "on", on: "signal", dark: "#101207", light: "#101207" },
  "bad-fill": { role: "fill", dark: "#FF7A66", light: "#B42318" },
  "on-bad": { role: "on", on: "bad-fill", dark: "#101207", light: "#FFFFFF" },

  paper: { role: "paper-surface", dark: "#F6F4EE", light: "#FFFFFF" },
  mark: { role: "paper-surface", dark: "#E6F7B5", light: "#EEF9CF" },
  "paper-ink": { role: "paper-text", dark: "#15161A", light: "#15161A" },
  "paper-ink-2": { role: "paper-text", dark: "#4A4C53", light: "#4A4C53" },
  "paper-signal": { role: "paper-text", dark: "#3B6300", light: "#3B6300" },

  line: { role: "line", dark: "#262A33", light: "#E3E1DA" },
  "line-2": { role: "line", dark: "#363B47", light: "#CFCCC3" },
  "paper-line": { role: "line", dark: "#E2DED3", light: "#E2DED3" },
} as const satisfies Record<string, Token>;

export type TokenName = keyof typeof TOKENS;

/** The accent of the system and the text on it, the same in both themes. */
export const ACCENT = { fill: TOKENS.signal.dark, text: TOKENS["on-signal"].dark } as const;

function block(theme: Theme): string {
  return Object.entries(TOKENS)
    .map(([name, t]) => `--${name}:${t[theme]};`)
    .join("");
}

/** The custom properties of both themes; dark is the default when no theme attribute is set. */
export function themeCss(): string {
  return (
    `:root,[data-theme="dark"]{${block("dark")}color-scheme:dark}` + `[data-theme="light"]{${block("light")}color-scheme:light}`
  );
}

export function isTheme(value: unknown): value is Theme {
  return typeof value === "string" && (THEMES as readonly string[]).includes(value);
}
