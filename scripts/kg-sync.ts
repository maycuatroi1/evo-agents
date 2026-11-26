import path from "node:path";
import { drizzle } from "drizzle-orm/node-postgres";
import { Pool } from "pg";
import * as schema from "../src/db/schema";
import { hubFetch } from "../src/lib/hub";
import { opsLogin, type Ops } from "../src/lib/kg/audience";
import { graphSpace, prepareSpaceChat, syncSpaceGraph } from "../src/lib/kg/store";
import { loadPreset } from "../src/lib/presets/loader";

// pnpm kg:sync <preset> [--dry-run]: for each brand space of the preset, make its audience chat on the hub (the
// first time) and keep its people equal to the space's members, then write the space's typed documents to the
// enterprise's hub project. DATABASE_URL names the workspace's database, HUB_URL the hub, and EVO_HUB_TOKEN a token
// of an admin of the project (the workspace's ops identity, the one the app uses too), read from the environment and
// never printed. The chats it makes are its own, so it is the one that can remove a person who left a space; a chat
// a person made is replaced by one of its own. Someone the hub would not take out is printed as "access not revoked"
// and makes the run fail.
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
let failed = 0;
let ops: Ops | null = null;
if (!dry) {
  const hub = (p: string, init: RequestInit) => hubFetch(hubUrl!, token!, p, init);
  ops = { hub, login: await opsLogin(hub) };
}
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
    const chat = await prepareSpaceChat(db, ops!, space);
    const r = chat.reconciled;
    const replaced = chat.replaced ? `, replacing chat ${chat.replaced.chatId} made by ${chat.replaced.createdBy || "someone else"}` : "";
    console.log(
      `${brand.slug}: chat ${chat.chatId} ${chat.created ? `created${replaced}` : `+${r?.added.length ?? 0} -${r?.removed.length ?? 0}`}`,
    );
    for (const n of r?.notAdded ?? []) console.error(`${brand.slug}: ${n.login} not added to chat ${chat.chatId} (${n.status})`);
    for (const n of r?.notRevoked ?? []) {
      failed += 1;
      console.error(`${brand.slug}: access not revoked: ${n.login} left the space but stays in chat ${chat.chatId} (${n.status})`);
    }
    const result = await syncSpaceGraph(db, ops!.hub, space);
    const by = (a: string) => result.outcomes.filter((o) => o.action === a).length;
    console.log(`${brand.slug}: ${result.documents} documents, ${by("written")} written, ${by("unchanged")} unchanged, ${by("failed")} failed`);
    if (result.status === "unavailable") {
      failed += 1;
      console.error(`${brand.slug}: ${result.message} (${result.route}, ${result.code})`);
    }
    if (chat.replaced && (result.status !== "done" || by("failed") > 0)) {
      failed += 1;
      console.error(`${brand.slug}: access not revoked: documents not rewritten still name chat ${chat.replaced.chatId}`);
    }
  } catch (e) {
    failed += 1;
    console.error(`${brand.slug}: ${e instanceof Error ? e.message : String(e)}`);
  }
}
await pool.end();
process.exit(failed ? 1 : 0);
