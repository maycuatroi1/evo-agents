import path from "node:path";
import { loadPreset } from "../src/lib/presets/loader";
import { seedPreset } from "../src/lib/presets/seed";
import { closeAll, forEachOrg, ORG_USAGE, orgScope } from "./org-scope";

// pnpm seed <preset> [--org <slug> | --all-orgs]: load presets/<preset> (the first argument, else PRESET) into each
// organization's database. Without either flag it seeds the only organization there is.
const scope = orgScope(process.argv.slice(2));
const name = scope.rest.find((a) => !a.startsWith("--")) ?? process.env.PRESET;
if (!name || !process.env.CONTROL_DATABASE_URL) {
  console.error(`usage: CONTROL_DATABASE_URL=... pnpm seed <preset directory name under presets/> [${ORG_USAGE}]`);
  process.exit(2);
}
let failed = 0;
try {
  const preset = await loadPreset(path.resolve("presets", name));
  failed = await forEachOrg(await scope.orgs(), async (org, db) => {
    const result = await seedPreset(db as never, preset);
    console.log(`${org.slug}: seeded preset ${preset.manifest.id}: ${result.spaces} spaces, ${result.prompts} prompts, ${result.skills} skills`);
  });
} catch (e) {
  failed += 1;
  console.error(e instanceof Error ? e.message : String(e));
} finally {
  await closeAll();
}
process.exit(failed ? 1 : 0);
