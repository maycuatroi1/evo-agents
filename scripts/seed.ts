import path from "node:path";
import { Pool } from "pg";
import { drizzle } from "drizzle-orm/node-postgres";
import * as schema from "../src/db/schema";
import { loadPreset } from "../src/lib/presets/loader";
import { seedPreset } from "../src/lib/presets/seed";

// pnpm seed [preset]: load presets/<preset> (PRESET env, else the first argument) into DATABASE_URL.
const name = process.argv[2] ?? process.env.PRESET;
const url = process.env.DATABASE_URL;
if (!name || !url) {
  console.error("usage: DATABASE_URL=... pnpm seed <preset directory name under presets/>");
  process.exit(2);
}
const pool = new Pool({ connectionString: url });
const preset = await loadPreset(path.resolve("presets", name));
const result = await seedPreset(drizzle(pool, { schema }) as never, preset);
console.log(`seeded preset ${preset.manifest.id}: ${result.spaces} spaces, ${result.prompts} prompts`);
await pool.end();
