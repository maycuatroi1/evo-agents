import { z } from "zod";
import { StandardSchema } from "../brain/check";
import { SOP_KEYS } from "../create/flow";
import type { CrewPreset } from "../crew/roles";
import type { SkillFile } from "../skills/format";
import { ReviewConfigPatchSchema, type ReviewConfigPatch } from "../review/config";

const slug = z.string().regex(/^[a-z0-9][a-z0-9-]{0,59}$/);

export const LayerSchema = z.object({
  layer: z.number().int().min(1).max(5),
  title: z.string().min(1),
  body: z.string().min(1),
});

export const BrandSchema = z.object({
  slug,
  name: z.string().min(1),
  hubProject: z.string().optional(),
  layers: z
    .array(LayerSchema)
    .length(5)
    .refine((ls) => new Set(ls.map((l) => l.layer)).size === 5, "the five knowledge layers must be 1 to 5, once each"),
  bannedTerms: z.array(z.object({ term: z.string().min(1), reason: z.string().optional() })).default([]),
  /** Layer 5 as checks an output must pass. */
  standards: z.array(StandardSchema).default([]),
});

export const CostsSchema = z.object({
  currency: z.string().min(1).max(8),
  perFormat: z.record(z.string(), z.number().nonnegative()),
});

export const TeamSchema = z.object({ slug, name: z.string().min(1) });

export const PopPromptSchema = z.object({
  slug,
  version: z.number().int().min(1).default(1),
  brand: slug.optional(),
  sop: z.enum(SOP_KEYS).optional(),
  team: slug.optional(),
  purpose: z.string().min(1),
  organizationContext: z.string().min(1),
  promptDetail: z.string().min(1),
});

export const PresetManifestSchema = z.object({
  id: slug,
  name: z.string().min(1),
  version: z.string().min(1),
});

/** review.json: the sign-off chain and the gates every brand space of the preset starts with, and a brand's own. */
export const PresetReviewSchema = ReviewConfigPatchSchema.extend({
  brands: z.record(slug, ReviewConfigPatchSchema).optional(),
});

export const SkillSourceSchema = z.object({
  label: z.string().min(1),
  url: z.string().url(),
  commit: z.string().regex(/^[0-9a-f]{40}$/),
  license: z.string().min(1),
});

export const SkillScoresSchema = z.record(z.string(), z.number().min(0).max(1));

export interface PresetSkills {
  source: z.infer<typeof SkillSourceSchema>;
  /** skills/evals.json: the share of cases each skill passed, by skill name. */
  scores: Record<string, number>;
  items: { name: string; files: SkillFile[] }[];
}

export type Brand = z.infer<typeof BrandSchema>;
export type Team = z.infer<typeof TeamSchema>;
export type PopPrompt = z.infer<typeof PopPromptSchema>;
export type PresetManifest = z.infer<typeof PresetManifestSchema>;
export type Costs = z.infer<typeof CostsSchema>;

export interface Preset {
  manifest: PresetManifest;
  brands: Brand[];
  teams: Team[];
  prompts: PopPrompt[];
  costs: Costs | null;
  /** crew.json: the six agents of each brand space's crew; null: the role defaults. */
  crew: CrewPreset | null;
  /** review.json: the chain and the gates a brand space starts with, by brand slug; a brand with none takes the
   * defaults (src/lib/review/config.ts). */
  review: Record<string, ReviewConfigPatch>;
  /** skills/: the skills every brand space of the preset installs, null when the preset has none. */
  skills: PresetSkills | null;
}
