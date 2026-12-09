// Compose without a model: a still with the brand lock's master logo placed as the file is, byte for byte, and the
// approved copy set as written, inside a safe area. The result is an SVG that embeds both images, so nothing of the
// logo is redrawn, recoloured or resampled by a model.

export const SIZES: Record<string, [number, number]> = { "16:9": [1920, 1080], "4:5": [1080, 1350], "1:1": [1080, 1080], "9:16": [1080, 1920] };

/** The margin no logo or copy enters, as a share of the shorter side. */
export const SAFE_SHARE = 0.06;

export interface Embedded {
  bytes: Uint8Array;
  contentType: string;
}

export interface ComposeInput {
  aspect: string;
  /** The still underneath, or a flat tone with its title when the image is a sandbox stand-in. */
  base: Embedded | { tone: string; label: string };
  logo: Embedded | null;
  copy: string[];
  placement: string;
  /** The logo's width and its margin as shares of the shorter side, when the brand lock lays them down. */
  logoSize?: number;
  logoMargin?: number;
}

export const LOGO_SHARE = 0.2;

/** The flat tone under a still that a sandbox stand-in leaves. */
export const TONE_STAND_IN = "#1E2A44";

/** Whether a tone reads as dark: the logo on it is the white file when the lock has one. */
export function isDarkTone(tone: string): boolean {
  const m = /^#([0-9a-fA-F]{2})([0-9a-fA-F]{2})([0-9a-fA-F]{2})$/.exec(tone);
  if (!m) return false;
  const [r, g, b] = [m[1]!, m[2]!, m[3]!].map((h) => parseInt(h, 16));
  return (0.2126 * r! + 0.7152 * g! + 0.0722 * b!) / 255 < 0.5;
}

const esc = (s: string) => s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!);

const dataUri = (e: Embedded) => `data:${e.contentType};base64,${Buffer.from(e.bytes).toString("base64")}`;

/** Lines of at most `max` characters, broken at spaces. */
export function wrap(text: string, max: number): string[] {
  const out: string[] = [];
  for (const para of text.split(/\n+/)) {
    let line = "";
    for (const word of para.split(/\s+/).filter(Boolean)) {
      if (line && line.length + 1 + word.length > max) {
        out.push(line);
        line = word;
      } else line = line ? `${line} ${word}` : word;
    }
    if (line) out.push(line);
  }
  return out;
}

export function composeSvg(input: ComposeInput): string {
  const [w, h] = SIZES[input.aspect] ?? SIZES["4:5"]!;
  const safe = Math.round(Math.min(w, h) * (input.logoMargin ?? SAFE_SHARE));
  const logoW = Math.round(Math.min(w, h) * (input.logoSize ?? LOGO_SHARE));
  const right = input.placement.endsWith("right");
  const top = input.placement.startsWith("top");
  const parts: string[] = [`<svg xmlns="http://www.w3.org/2000/svg" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}">`];
  if ("bytes" in input.base) parts.push(`<image href="${dataUri(input.base)}" x="0" y="0" width="${w}" height="${h}" preserveAspectRatio="xMidYMid slice"/>`);
  else {
    parts.push(`<rect width="${w}" height="${h}" fill="${/^#[0-9a-fA-F]{6}$/.test(input.base.tone) ? input.base.tone : "#1E2A44"}"/>`);
    parts.push(`<text x="${w / 2}" y="${h / 2}" fill="#FFFFFF" fill-opacity="0.5" font-family="Inter, Arial, sans-serif" font-size="${Math.round(w / 30)}" text-anchor="middle">${esc(input.base.label.slice(0, 80))}</text>`);
  }
  if (input.logo) {
    const x = right ? w - safe - logoW : safe;
    const y = top ? safe : h - safe - logoW;
    // The master as uploaded: placed and scaled to fit its box, never altered.
    parts.push(`<image data-lock="master" href="${dataUri(input.logo)}" x="${x}" y="${y}" width="${logoW}" height="${logoW}" preserveAspectRatio="xMidYMid meet"/>`);
  }
  const size = Math.round(w / 22);
  const lines = input.copy.flatMap((c) => wrap(c, Math.floor((w - 2 * safe) / (size * 0.55)))).slice(0, 8);
  if (lines.length) {
    // The copy sits on the side the logo leaves free.
    const startY = top ? h - safe - (lines.length - 1) * size * 1.25 : safe + size;
    parts.push(`<g font-family="Inter, Arial, sans-serif" font-size="${size}" font-weight="600" fill="#FFFFFF">`);
    lines.forEach((l, i) => parts.push(`<text x="${safe}" y="${Math.round(startY + i * size * 1.25)}">${esc(l)}</text>`));
    parts.push("</g>");
  }
  parts.push("</svg>");
  return parts.join("");
}
