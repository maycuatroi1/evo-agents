import path from "node:path";
import { eq } from "drizzle-orm";
import type { Db } from "../src/db/client";
import * as schema from "../src/db/schema";
import { crewOf, curatorOf, syncCrew } from "../src/lib/crew/profiles";
import type { CrewRole } from "../src/lib/crew/roles";
import { hubFetch } from "../src/lib/hub";
import { loadPreset } from "../src/lib/presets/loader";
import { skillsByRole } from "../src/lib/skills/model";
import { closeAll, forEachOrg, ORG_USAGE, orgScope } from "./org-scope";

// pnpm crew:sync <preset> [--dry-run] [--org <slug> | --all-orgs]: create or update, on each brand's hub project, the six agent profiles of its
// crew and the Curator's (runs_on hub, each with its permission ceiling). HUB_URL names the hub; EVO_HUB_TOKEN is a token of an admin of
// the projects, read from the environment and never printed. A brand with no hubProject is skipped. With
// CONTROL_DATABASE_URL, it runs for each organization (the only one without --org or --all-orgs), and each agent's
// skill axis allows the skills of the space that are on and assigned to it in that organization's database
// (src/lib/skills); without it, the skill axis stays closed.
const scope = orgScope(process.argv.slice(2));
const args = scope.rest;
const dry = args.includes("--dry-run");
const name = args.find((a) => !a.startsWith("--")) ?? process.env.PRESET;
const hubUrl = process.env.HUB_URL?.replace(/\/+$/, "");
const token = process.env.EVO_HUB_TOKEN;
if (!name || (!dry && (!hubUrl || !token))) {
  console.error(`usage: HUB_URL=... EVO_HUB_TOKEN=... pnpm crew:sync <preset directory name under presets/> [--dry-run] [${ORG_USAGE}]`);
  process.exit(2);
}
const preset = await loadPreset(path.resolve("presets", name));

async function skillsOf(d: Db | null, slug: string): Promise<Record<CrewRole, string[]> | undefined> {
  if (!d) return undefined;
  const [space] = await d.select({ id: schema.spaces.id }).from(schema.spaces).where(eq(schema.spaces.slug, slug));
  if (!space) return undefined;
  const s = schema.skills;
  return skillsByRole(await d.select({ name: s.name, status: s.status, liveVersionId: s.liveVersionId, agents: s.agents }).from(s).where(eq(s.spaceId, space.id)));
}

async function syncAll(d: Db | null, prefix: string): Promise<number> {
  let failed = 0;
  for (const brand of preset.brands) {
    const space = { slug: brand.slug, name: brand.name };
    const crew = [...crewOf(space, preset.crew ?? undefined, await skillsOf(d, brand.slug)), curatorOf(space, preset.crew ?? undefined)];
    if (!brand.hubProject) {
      console.log(`${prefix}${brand.slug}: no hubProject, skipped`);
      continue;
    }
    if (dry) {
      for (const m of crew) console.log(`${prefix}${brand.slug}: would sync @${m.handle} on ${brand.hubProject}`);
      continue;
    }
    try {
      const done = await syncCrew((p, init) => hubFetch(hubUrl!, token!, p, init), brand.hubProject, crew);
      for (const r of done) console.log(`${prefix}${brand.slug}: @${r.handle} ${r.action}`);
    } catch (e) {
      failed += 1;
      console.error(`${prefix}${brand.slug}: ${e instanceof Error ? e.message : String(e)}`);
    }
  }
  return failed;
}

let failed = 0;
try {
  if (process.env.CONTROL_DATABASE_URL) {
    const errored = await forEachOrg(await scope.orgs(), async (org, d) => {
      failed += await syncAll(d, `${org.slug}/`);
    });
    failed += errored;
  } else {
    failed = await syncAll(null, "");
  }
} catch (e) {
  failed += 1;
  console.error(e instanceof Error ? e.message : String(e));
} finally {
  await closeAll();
}
process.exit(failed ? 1 : 0);
