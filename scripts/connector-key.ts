import { readFileSync } from "node:fs";
import { sql } from "drizzle-orm";
import * as schema from "../src/db/schema";
import { adapterConnector } from "../src/lib/connectors/registry";
import { orgVault } from "../src/lib/connectors/vault";
import { closeAll, forEachOrg, ORG_USAGE, orgScope } from "./org-scope";

// pnpm connector:key <connector> [--by <login>] [--org <slug> | --all-orgs]: add or rotate an adapter connector's key from stdin, sealed under
// the organization's key as the Connectors screen seals it, for an operator who keeps keys in a secret store rather
// than pasting them into a browser. Stdin is the key itself for a one-field connector, or a JSON object of its
// fields. It is written to the organization's database (the only one without --org or --all-orgs). The key is never printed; the approvals and the brand-space switch stay on the Connectors screen.
const scope = orgScope(process.argv.slice(2));
const args = scope.rest;
const id = args.find((a) => !a.startsWith("--"));
const byAt = args.indexOf("--by");
const by = byAt >= 0 ? args[byAt + 1] : "operator";
const c = id ? adapterConnector(id) : undefined;
if (!process.env.CONTROL_DATABASE_URL || !c) {
  console.error(`usage: CONTROL_DATABASE_URL=... PLATFORM_MASTER_KEY=... pnpm connector:key <adapter connector> [--by <login>] [${ORG_USAGE}] < key`);
  process.exit(2);
}
const raw = readFileSync(0, "utf8").trim();
const names = c.keyFields.map((f) => f.name);
let fields: Record<string, string>;
try {
  fields = names.length === 1 && !raw.startsWith("{") ? { [names[0]!]: raw } : (JSON.parse(raw) as Record<string, string>);
} catch {
  console.error(`${c.id} takes a JSON object of ${names.join(", ")} on stdin`);
  process.exit(2);
}
if (!names.every((n) => typeof fields[n] === "string" && fields[n]!.trim())) {
  console.error(`${c.id} takes ${names.join(", ")}`);
  process.exit(2);
}
const key = Object.fromEntries(names.map((n) => [n, fields[n]!.trim()]));
let failed = 0;
try {
  failed = await forEachOrg(await scope.orgs(), async (org, db) => {
    const sealed = orgVault(org).seal(c.id, key);
    await db
      .insert(schema.connectorKeys)
      .values({ connector: c.id, box: sealed.box, masterId: sealed.masterId, addedBy: by! })
      .onConflictDoUpdate({ target: schema.connectorKeys.connector, set: { box: sealed.box, masterId: sealed.masterId, rotatedAt: sql`now()` } });
    console.log(`${org.slug}: ${c.id}: key sealed (${names.join(", ")}), organization key ${sealed.masterId}`);
  });
} catch (e) {
  failed += 1;
  console.error(e instanceof Error ? e.message : String(e));
} finally {
  await closeAll();
}
process.exit(failed ? 1 : 0);
