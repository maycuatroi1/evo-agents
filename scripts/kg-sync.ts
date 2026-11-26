import path from "node:path";
import { drizzle } from "drizzle-orm/node-postgres";
import { Pool } from "pg";
import * as schema from "../src/db/schema";
import { hubFetch } from "../src/lib/hub";
import { graphSpace, prepareSpaceChat, syncSpaceGraph } from "../src/lib/kg/store";
import { loadPreset } from "../src/lib/presets/loader";

// pnpm kg:sync <preset> [--dry-run]: for each brand space of the preset, make its audience chat on the hub (the
// first time) and keep its people equal to the space's members, then write the space's typed documents to the
// enterprise's hub project. DATABASE_URL names the workspace's database, HUB_URL the hub, and EVO_HUB_TOKEN a token
// of an admin of the project, read from the environment and never printed. The chats it makes are its own, so it is
// the one that can remove a person who left a space.
const args = process.argv.slice(2);
const dry = args.includes("--dry-run");
const name = args.find((a) => !a.startsWith("--")) ?? process.env.PRESET;
const url = process.env.DATABASE_URL;
const hubUrl = process.env.HUB_URL?.replace(/\/+$/, "");
const token = process.env.EVO_HUB_TOKEN;
if (!name || !url || (!dry && (!hubUrl || !token))) {
  console.error("usage: DATABASE_URL=... HUB_URL=... EVO_HUB_TOKEN=... pnpm kg:sync <preset directory name under presets/> [--dry-run]");
  process.exit(2);
}
const preset = await loadPreset(path.resolve("presets", name));
const pool = new Pool({ connectionString: url });
const db = drizzle(pool, { schema }) as never;
const hub = (p: string, init: RequestInit) => hubFetch(hubUrl!, token!, p, init);
let failed = 0;
for (const brand of preset.brands) {
  const space = await graphSpace(db, brand.slug);
  if (!space || !space.hubProject) {
    console.log(`${brand.slug}: ${space ? "no hubProject" : "not seeded"}, skipped`);
    continue;
  }
  if (dry) {
    console.log(`${brand.slug}: would ${space.chatId ? `reconcile chat ${space.chatId}` : "create its audience chat"} and sync on ${space.hubProject}`);
    continue;
  }
  try {
    const chat = await prepareSpaceChat(db, hub, space);
    const r = chat.reconciled;
    console.log(
      `${brand.slug}: chat ${chat.chatId} ${chat.created ? "created" : `+${r?.added.length ?? 0} -${r?.removed.length ?? 0}, ${r?.refused.length ?? 0} refused`}`,
    );
    const result = await syncSpaceGraph(db, hub, space);
    const by = (a: string) => result.outcomes.filter((o) => o.action === a).length;
    console.log(`${brand.slug}: ${result.documents} documents, ${by("written")} written, ${by("unchanged")} unchanged, ${by("failed")} failed`);
    if (result.status === "unavailable") {
      failed += 1;
      console.error(`${brand.slug}: ${result.message} (${result.route}, ${result.code})`);
    }
  } catch (e) {
    failed += 1;
    console.error(`${brand.slug}: ${e instanceof Error ? e.message : String(e)}`);
  }
}
await pool.end();
process.exit(failed ? 1 : 0);
