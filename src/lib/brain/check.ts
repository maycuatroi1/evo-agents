import { z } from "zod";

// The automatic checks of the five-layer brand brain on an output: layer 2's banned vocabulary and layer 5's
// leadership standards. Both compare text folded the same way (case, accents and the Vietnamese d aside), and a
// phrase matches as whole words only, so "safe" never matches inside "unsafe".

export const LAYERS = [
  { layer: 1, key: "foundation", label: "Brand foundation" },
  { layer: 2, key: "voice", label: "Voice and banned vocabulary" },
  { layer: 3, key: "audience", label: "Audience and insight" },
  { layer: 4, key: "visual", label: "Visual system" },
  { layer: 5, key: "leadership", label: "Leadership approval standard" },
] as const;

export const STANDARD_KINDS = ["requires", "forbids", "max_words", "min_words"] as const;
export type StandardKind = (typeof STANDARD_KINDS)[number];

export const StandardSchema = z
  .object({
    code: z.string().regex(/^[a-z0-9][a-z0-9-]{0,59}$/),
    label: z.string().trim().min(1).max(300),
    kind: z.enum(STANDARD_KINDS),
    value: z.string().trim().min(1).max(300),
  })
  .refine((s) => !s.kind.endsWith("_words") || /^[1-9][0-9]{0,5}$/.test(s.value), {
    message: "a word limit is a whole number",
    path: ["value"],
  });
export type Standard = z.infer<typeof StandardSchema>;

export interface BannedTerm {
  term: string;
  reason?: string | null;
}

export function fold(text: string): string {
  return text.normalize("NFD").replace(/\p{M}/gu, "").replace(/[đĐ]/g, "d").toLowerCase();
}

function escape(s: string): string {
  return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/** How many times `phrase` occurs in `text` as whole words, folded. */
export function occurrences(text: string, phrase: string): number {
  const p = fold(phrase).trim();
  if (!p) return 0;
  const re = new RegExp(`(?<![\\p{L}\\p{N}])${escape(p).replace(/\s+/g, "\\s+")}(?![\\p{L}\\p{N}])`, "gu");
  return fold(text).match(re)?.length ?? 0;
}

export function wordCount(text: string): number {
  return text.match(/[\p{L}\p{N}]+(?:['’-][\p{L}\p{N}]+)*/gu)?.length ?? 0;
}

export interface BannedHit {
  term: string;
  reason: string | null;
  count: number;
}

/** Layer 2: every banned term the text uses, with how often; empty when the text is clean. */
export function scanBanned(text: string, terms: BannedTerm[]): BannedHit[] {
  const hits: BannedHit[] = [];
  for (const t of terms) {
    const count = occurrences(text, t.term);
    if (count > 0) hits.push({ term: t.term, reason: t.reason ?? null, count });
  }
  return hits;
}

export interface StandardResult {
  code: string;
  label: string;
  passed: boolean;
  detail: string;
}

/** Layer 5: each leadership standard, passed or not, with why. */
export function checkStandards(text: string, standards: Standard[]): StandardResult[] {
  const words = wordCount(text);
  return standards.map((s) => {
    const base = { code: s.code, label: s.label };
    switch (s.kind) {
      case "requires": {
        const n = occurrences(text, s.value);
        return { ...base, passed: n > 0, detail: n > 0 ? `names "${s.value}"` : `does not name "${s.value}"` };
      }
      case "forbids": {
        const n = occurrences(text, s.value);
        return { ...base, passed: n === 0, detail: n === 0 ? `avoids "${s.value}"` : `uses "${s.value}" ${n} time(s)` };
      }
      case "max_words": {
        const max = Number(s.value);
        return { ...base, passed: words <= max, detail: `${words} words, at most ${max}` };
      }
      case "min_words": {
        const min = Number(s.value);
        return { ...base, passed: words >= min, detail: `${words} words, at least ${min}` };
      }
    }
  });
}

export interface BrainCheck {
  banned: BannedHit[];
  standards: StandardResult[];
  passed: boolean;
}

export function checkBrain(text: string, brain: { banned: BannedTerm[]; standards: Standard[] }): BrainCheck {
  const banned = scanBanned(text, brain.banned);
  const standards = checkStandards(text, brain.standards);
  return { banned, standards, passed: banned.length === 0 && standards.every((s) => s.passed) };
}
