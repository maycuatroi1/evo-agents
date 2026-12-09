// The placeholders a draft leaves for a person to fill: [RATE_24M], [TÊN_IN_HOA], {{name}}, <<price>>, TBD, lorem
// ipsum. A live version that still holds one is not approved, whichever gates the campaign runs. Pure.

const PLACEHOLDERS = [/\[\p{Lu}[\p{Lu}\p{N}_]*\]/gu, /\{\{[^{}\n]{1,60}\}\}/g, /<<[^<>\n]{1,60}>>/g, /\b(?:TBD|TODO|XXX)\b/g, /lorem ipsum/gi];

/** The placeholders left in a text, each once, in the order they appear: [RATE_24M], {{name}}, <<price>>, TBD. */
export function findPlaceholders(text: string): string[] {
  const hits: { at: number; token: string }[] = [];
  for (const re of PLACEHOLDERS) for (const m of text.matchAll(re)) hits.push({ at: m.index, token: m[0] });
  return [...new Set(hits.sort((a, b) => a.at - b.at).map((h) => h.token))];
}

export interface PlaceholderHit {
  format: string;
  token: string;
}

/** The placeholders left in the bodies and notes of the live versions, by format. */
export function placeholderHits(heads: { format: string; body: string | null; note: string | null }[]): PlaceholderHit[] {
  return heads.flatMap((h) => findPlaceholders([h.body, h.note].filter(Boolean).join("\n")).map((token) => ({ format: h.format, token })));
}
