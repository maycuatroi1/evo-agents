import { readFileSync } from "node:fs";
import { sql } from "drizzle-orm";
import { drizzle } from "drizzle-orm/node-postgres";
import { Pool } from "pg";
import * as schema from "../src/db/schema";
import { adapterConnector } from "../src/lib/connectors/registry";
import { vaultFrom } from "../src/lib/connectors/vault";

// pnpm connector:key <connector> [--by <login>]: add or rotate an adapter connector's key from stdin, sealed under
// CONNECTOR_MASTER_KEY as the Connectors screen seals it, for an operator who keeps keys in a secret store rather
// than pasting them into a browser. Stdin is the key itself for a one-field connector, or a JSON object of its
// fields. The key is never printed; the approvals and the brand-space switch stay on the Connectors screen.
const args = process.argv.slice(2);
const id = args.find((a) => !a.startsWith("--"));
const byAt = args.indexOf("--by");
const by = byAt >= 0 ? args[byAt + 1] : "operator";
const url = process.env.DATABASE_URL;
const c = id ? adapterConnector(id) : undefined;
if (!url || !c) {
  console.error("usage: DATABASE_URL=... CONNECTOR_MASTER_KEY=... pnpm connector:key <adapter connector> [--by <login>] < key");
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
const sealed = vaultFrom().seal(c.id, Object.fromEntries(names.map((n) => [n, fields[n]!.trim()])));
const pool = new Pool({ connectionString: url });
const db = drizzle(pool, { schema });
await db
  .insert(schema.connectorKeys)
  .values({ connector: c.id, box: sealed.box, masterId: sealed.masterId, addedBy: by! })
  .onConflictDoUpdate({ target: schema.connectorKeys.connector, set: { box: sealed.box, masterId: sealed.masterId, rotatedAt: sql`now()` } });
await pool.end();
console.log(`${c.id}: key sealed (${names.join(", ")}), master key ${sealed.masterId}`);
