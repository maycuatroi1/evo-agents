import type { KnowledgeStatus } from "../knowledge/lifecycle";
import { z } from "zod";
import { SOP_KEYS } from "../create/flow";
import { fold } from "../brain/check";

// The P.O.P prompt library of a brand space: Purpose, Organization context, Prompt detail. A template is a slug with
// versions v1, v2, ...: a version is never changed, an edit writes the next one, and the library shows the latest
// version of each slug. Reuse is counted per version and summed per slug. Built for libraries of several hundred
// templates: search folds case and accents, every word of the query must match, and results come a page at a time.

export interface PopTemplate {
  id: string;
  slug: string;
  version: number;
  sop: string | null;
  teamSlug: string | null;
  purpose: string;
  organizationContext: string;
  promptDetail: string;
  reuseCount: number;
  /** The lifecycle: a new version is a draft until the Creative Director approves it; only an approved version inside
   * its window is used. */
  status?: KnowledgeStatus;
  validFrom?: Date | null;
  validUntil?: Date | null;
}

export const PopInput = z.object({
  slug: z.string().regex(/^[a-z0-9][a-z0-9-]{0,59}$/),
  sop: z.enum(SOP_KEYS).nullable().optional(),
  teamSlug: z.string().regex(/^[a-z0-9][a-z0-9-]{0,59}$/).nullable().optional(),
  purpose: z.string().trim().min(1).max(2000),
  organizationContext: z.string().trim().min(1).max(4000),
  promptDetail: z.string().trim().min(1).max(8000),
});
export type PopInput = z.infer<typeof PopInput>;

export const PAGE_SIZE = 25;

export interface LibraryEntry extends PopTemplate {
  versions: number;
  /** Reuse of every version of the slug. */
  totalReuse: number;
}

/** The latest version of each slug, with the number of versions and the reuse of all of them. */
export function latestVersions(all: PopTemplate[]): LibraryEntry[] {
  const bySlug = new Map<string, PopTemplate[]>();
  for (const t of all) bySlug.set(t.slug, [...(bySlug.get(t.slug) ?? []), t]);
  return [...bySlug.values()].map((vs) => {
    const latest = vs.reduce((a, b) => (b.version > a.version ? b : a));
    return { ...latest, versions: vs.length, totalReuse: vs.reduce((n, v) => n + v.reuseCount, 0) };
  });
}

export interface Query {
  q?: string;
  sop?: string;
  team?: string;
  page?: number;
}

/** One page of the library's latest versions matching the query, the most reused first, then by slug. */
export function searchLibrary(all: PopTemplate[], query: Query) {
  const words = fold(query.q ?? "").split(/[^\p{L}\p{N}]+/u).filter(Boolean);
  const matches = latestVersions(all).filter((t) => {
    if (query.sop && t.sop !== query.sop) return false;
    if (query.team && t.teamSlug !== query.team) return false;
    if (words.length === 0) return true;
    const hay = fold([t.slug, t.purpose, t.organizationContext, t.promptDetail].join(" "));
    return words.every((w) => hay.includes(w));
  });
  matches.sort((a, b) => b.totalReuse - a.totalReuse || a.slug.localeCompare(b.slug));
  const pages = Math.max(1, Math.ceil(matches.length / PAGE_SIZE));
  const page = Math.min(Math.max(1, Math.floor(query.page ?? 1)), pages);
  return { total: matches.length, page, pages, items: matches.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE) };
}

/** The version an edit of `slug` writes: one past the highest there is, 1 for a new slug. */
export function nextPopVersion(all: Pick<PopTemplate, "slug" | "version">[], slug: string): number {
  return all.filter((t) => t.slug === slug).reduce((m, t) => Math.max(m, t.version), 0) + 1;
}

/** Every version of a slug, the newest first. */
export function historyOf<T extends Pick<PopTemplate, "slug" | "version">>(all: T[], slug: string): T[] {
  return all.filter((t) => t.slug === slug).sort((a, b) => b.version - a.version);
}

/** The prompt a template makes, in the order P.O.P names them. */
export function composePop(t: Pick<PopTemplate, "purpose" | "organizationContext" | "promptDetail">): string {
  return `Purpose: ${t.purpose}\n\nOrganization context: ${t.organizationContext}\n\nPrompt detail: ${t.promptDetail}`;
}

/** The share of campaigns that used at least one template, 0 to 1; null without a campaign. */
export function reuseRate(campaignIds: string[], uses: { campaignId: string | null }[]): number | null {
  if (campaignIds.length === 0) return null;
  const used = new Set(uses.map((u) => u.campaignId));
  return campaignIds.filter((id) => used.has(id)).length / campaignIds.length;
}
