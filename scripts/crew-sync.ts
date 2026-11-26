import path from "node:path";
import { crewOf, curatorOf, syncCrew } from "../src/lib/crew/profiles";
import { hubFetch } from "../src/lib/hub";
import { loadPreset } from "../src/lib/presets/loader";

// pnpm crew:sync <preset> [--dry-run]: create or update, on each brand's hub project, the six agent profiles of its
// crew and the Curator's (runs_on hub, each with its permission ceiling). HUB_URL names the hub; EVO_HUB_TOKEN is a token of an admin of
// the projects, read from the environment and never printed. A brand with no hubProject is skipped.
const args = process.argv.slice(2);
const dry = args.includes("--dry-run");
const name = args.find((a) => !a.startsWith("--")) ?? process.env.PRESET;
const hubUrl = process.env.HUB_URL?.replace(/\/+$/, "");
const token = process.env.EVO_HUB_TOKEN;
if (!name || (!dry && (!hubUrl || !token))) {
  console.error("usage: HUB_URL=... EVO_HUB_TOKEN=... pnpm crew:sync <preset directory name under presets/> [--dry-run]");
  process.exit(2);
}
const preset = await loadPreset(path.resolve("presets", name));
let failed = 0;
for (const brand of preset.brands) {
  const space = { slug: brand.slug, name: brand.name };
  const crew = [...crewOf(space, preset.crew ?? undefined), curatorOf(space, preset.crew ?? undefined)];
  if (!brand.hubProject) {
    console.log(`${brand.slug}: no hubProject, skipped`);
    continue;
  }
  if (dry) {
    for (const m of crew) console.log(`${brand.slug}: would sync @${m.handle} on ${brand.hubProject}`);
    continue;
  }
  try {
    const done = await syncCrew((p, init) => hubFetch(hubUrl!, token!, p, init), brand.hubProject, crew);
    for (const d of done) console.log(`${brand.slug}: @${d.handle} ${d.action}`);
  } catch (e) {
    failed += 1;
    console.error(`${brand.slug}: ${e instanceof Error ? e.message : String(e)}`);
  }
}
process.exit(failed ? 1 : 0);
