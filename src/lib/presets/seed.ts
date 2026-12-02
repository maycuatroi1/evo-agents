import { sql } from "drizzle-orm";
import type { Db } from "@/db/client";
import { bannedTerms, knowledgeLayers, leadershipStandards, popPrompts, spaces, teams } from "@/db/schema";
import type { Preset } from "./schema";

/** Write a preset into the database, idempotently: a second run updates what the first made and adds nothing. */
export async function seedPreset(db: Db, preset: Preset): Promise<{ spaces: number; prompts: number }> {
  let promptCount = 0;
  const outsourceCosts = preset.costs ?? { currency: "", perFormat: {} };
  await db.transaction(async (tx) => {
    for (const brand of preset.brands) {
      const [space] = await tx
        .insert(spaces)
        .values({
          slug: brand.slug,
          name: brand.name,
          hubProject: brand.hubProject,
          presetId: preset.manifest.id,
          outsourceCosts,
          reviewConfig: preset.review[brand.slug] ?? null,
        })
        .onConflictDoUpdate({
          target: spaces.slug,
          // The chain and the gates the space's admin set stay; the preset's fill a space that has none.
          set: { name: brand.name, hubProject: brand.hubProject, presetId: preset.manifest.id, outsourceCosts, reviewConfig: sql`coalesce(${spaces.reviewConfig}, excluded.review_config)` },
        })
        .returning({ id: spaces.id });
      if (!space) throw new Error(`could not write space ${brand.slug}`);
      for (const l of brand.layers) {
        await tx
          .insert(knowledgeLayers)
          .values({ spaceId: space.id, layer: l.layer, title: l.title, body: l.body })
          .onConflictDoUpdate({
            target: [knowledgeLayers.spaceId, knowledgeLayers.layer],
            set: { title: l.title, body: l.body },
          });
      }
      for (const b of brand.bannedTerms) {
        await tx
          .insert(bannedTerms)
          .values({ spaceId: space.id, term: b.term, reason: b.reason })
          .onConflictDoUpdate({ target: [bannedTerms.spaceId, bannedTerms.term], set: { reason: b.reason } });
      }
      for (const st of brand.standards) {
        await tx
          .insert(leadershipStandards)
          .values({ spaceId: space.id, ...st })
          .onConflictDoUpdate({
            target: [leadershipStandards.spaceId, leadershipStandards.code],
            set: { label: st.label, kind: st.kind, value: st.value },
          });
      }
      for (const t of preset.teams) {
        await tx
          .insert(teams)
          .values({ spaceId: space.id, slug: t.slug, name: t.name })
          .onConflictDoUpdate({ target: [teams.spaceId, teams.slug], set: { name: t.name } });
      }
      for (const p of preset.prompts.filter((p) => !p.brand || p.brand === brand.slug)) {
        await tx
          .insert(popPrompts)
          .values({
            spaceId: space.id,
            slug: p.slug,
            version: p.version,
            sop: p.sop,
            teamSlug: p.team,
            purpose: p.purpose,
            organizationContext: p.organizationContext,
            promptDetail: p.promptDetail,
          })
          .onConflictDoUpdate({
            target: [popPrompts.spaceId, popPrompts.slug, popPrompts.version],
            set: {
              sop: p.sop,
              teamSlug: p.team,
              purpose: p.purpose,
              organizationContext: p.organizationContext,
              promptDetail: p.promptDetail,
            },
          });
        promptCount += 1;
      }
    }
  });
  return { spaces: preset.brands.length, prompts: promptCount };
}
