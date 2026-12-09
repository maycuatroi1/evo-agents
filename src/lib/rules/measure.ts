import { fold } from "../brain/check";

// The checks a brand rule makes without a model, before any vision model is asked: the colours, the typefaces and
// where the text and the logo sit on a still, read from the still itself, and whether a copy that states a figure
// carries a disclaimer. A composed still is an SVG (flow/compose.ts), so all of it is read from its markup; a raster
// image cannot be measured here and goes to the vision check. Pure and browser-safe.

/** What a still holds, as measured from its file. */
export interface ImageFacts {
  width: number;
  height: number;
  /** Every fill and stroke colour, as #rrggbb, the embedded photo left out. */
  colors: string[];
  /** Every font family named, the first of each list, lower case. */
  fonts: string[];
  /** The boxes of the copy and the logo. */
  boxes: { kind: "text" | "logo"; label: string; x: number; y: number; w: number; h: number }[];
}

const NAMED: Record<string, string> = { white: "#ffffff", black: "#000000", red: "#ff0000", blue: "#0000ff", green: "#008000" };

/** A colour as #rrggbb, or null when it is none, a gradient or unreadable. */
export function normalizeHex(raw: string): string | null {
  const v = raw.trim().toLowerCase();
  if (NAMED[v]) return NAMED[v]!;
  const short = /^#([0-9a-f])([0-9a-f])([0-9a-f])$/.exec(v);
  if (short) return `#${short[1]}${short[1]}${short[2]}${short[2]}${short[3]}${short[3]}`;
  const long = /^#[0-9a-f]{6}$/.exec(v);
  if (long) return v;
  const rgb = /^rgb\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*\)$/.exec(v);
  if (rgb) return `#${[rgb[1], rgb[2], rgb[3]].map((n) => Math.min(255, Number(n)).toString(16).padStart(2, "0")).join("")}`;
  return null;
}

const attr = (tag: string, name: string): string | null => new RegExp(`\\s${name}="([^"]*)"`).exec(tag)?.[1] ?? null;
const num = (tag: string, name: string): number => Number(attr(tag, name) ?? 0) || 0;

/** The facts of an SVG still; null when the file is not an SVG with a size. */
export function measureSvg(svg: string): ImageFacts | null {
  const root = /<svg\b[^>]*>/.exec(svg)?.[0];
  if (!root) return null;
  const box = attr(root, "viewBox")?.split(/[\s,]+/).map(Number);
  const width = num(root, "width") || box?.[2] || 0;
  const height = num(root, "height") || box?.[3] || 0;
  if (!width || !height) return null;
  const colors = new Set<string>();
  const fonts = new Set<string>();
  const boxes: ImageFacts["boxes"] = [];
  const groupFont: string[] = [];
  let size = 0;
  for (const m of svg.matchAll(/<(\/?)([a-zA-Z]+)\b([^>]*?)(\/?)>([^<]*)/g)) {
    const [, close, name, rest, selfClose, inner] = m;
    const tag = ` ${rest}`;
    if (close) {
      if (name === "g") groupFont.pop();
      continue;
    }
    for (const a of ["fill", "stroke", "stop-color"]) {
      const c = attr(tag, a);
      const hex = c ? normalizeHex(c) : null;
      if (hex) colors.add(hex);
    }
    const family = attr(tag, "font-family");
    if (family) fonts.add(family.split(",")[0]!.trim().replace(/^['"]|['"]$/g, "").toLowerCase());
    if (name === "g" && !selfClose) {
      groupFont.push(attr(tag, "font-size") ?? groupFont.at(-1) ?? "");
      continue;
    }
    if (name === "image" && attr(tag, "data-lock") === "master") {
      boxes.push({ kind: "logo", label: "logo", x: num(tag, "x"), y: num(tag, "y"), w: num(tag, "width"), h: num(tag, "height") });
    }
    if (name === "text") {
      size = Number(attr(tag, "font-size") ?? groupFont.at(-1)) || 16;
      const text = (inner ?? "").trim();
      if (attr(tag, "fill-opacity") === "0.5" || !text) continue;
      const anchor = attr(tag, "text-anchor");
      const w = text.length * size * 0.55;
      const x = anchor === "middle" ? num(tag, "x") - w / 2 : anchor === "end" ? num(tag, "x") - w : num(tag, "x");
      boxes.push({ kind: "text", label: text.slice(0, 40), x, y: num(tag, "y") - size, w, h: size * 1.25 });
    }
  }
  return { width, height, colors: [...colors], fonts: [...fonts], boxes };
}

const rgb = (hex: string): [number, number, number] => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16)) as [number, number, number];

/** The distance between two colours in RGB, 0 to about 441. */
export function colorDistance(a: string, b: string): number {
  const [x, y] = [rgb(a), rgb(b)];
  return Math.hypot(x[0] - y[0], x[1] - y[1], x[2] - y[2]);
}

/** How far a colour may sit from the palette's nearest one and still be on it. */
export const PALETTE_TOLERANCE = 24;

/** The colours of the still off the palette; white and black are always allowed for copy. */
export function offPalette(facts: ImageFacts, palette: string[], tolerance = PALETTE_TOLERANCE): string[] {
  const allowed = [...palette.map((p) => normalizeHex(p)).filter((p): p is string => p !== null), "#ffffff", "#000000"];
  return facts.colors.filter((c) => !allowed.some((p) => colorDistance(c, p) <= tolerance));
}

/** The typefaces of the still the brand does not use. */
export function offFonts(facts: ImageFacts, fonts: string[]): string[] {
  const allowed = fonts.map((f) => f.trim().toLowerCase());
  return facts.fonts.filter((f) => !allowed.includes(f));
}

/** The copy and logo boxes that enter the margin, a share of the shorter side. */
export function outsideSafeArea(facts: ImageFacts, marginShare: number): string[] {
  const m = Math.min(facts.width, facts.height) * marginShare;
  const eps = 0.5;
  return facts.boxes
    .filter((b) => b.x < m - eps || b.y < m - eps || b.x + b.w > facts.width - m + eps || b.y + b.h > facts.height - m + eps)
    .map((b) => (b.kind === "logo" ? "the logo" : `"${b.label}"`));
}

const FIGURE = [
  /\d+(?:[.,]\d+)?\s?%/g,
  /(?:\$|€|£|₫)\s?\d[\d.,]*/g,
  /\d[\d.,]*\s?(?:đ|₫|vnd|vnđ|usd|eur|k|tr|triệu|trieu|tỷ|tỉ|ty|nghìn|ngàn|million|billion|m|bn)(?![\p{L}\p{N}])/giu,
  /\d+\s?(?:tháng|thang|năm|nam|ngày|ngay|months?|years?|days?)(?![\p{L}\p{N}])/giu,
];

/** The figures a copy states: rates, amounts and terms, each once. */
export function figuresIn(text: string): string[] {
  const hits: { at: number; v: string }[] = [];
  for (const re of FIGURE) for (const m of text.matchAll(re)) hits.push({ at: m.index, v: m[0].trim() });
  return [...new Set(hits.sort((a, b) => a.at - b.at).map((h) => h.v))];
}

/** Whether the copy carries one of the disclaimers, accents and case folded. */
export function hasDisclaimer(text: string, disclaimers: string[]): boolean {
  const folded = fold(text);
  return disclaimers.some((d) => fold(d).trim() !== "" && folded.includes(fold(d).trim()));
}
