import { drizzle } from "drizzle-orm/node-postgres";
import { migrate } from "drizzle-orm/node-postgres/migrator";
import { Pool } from "pg";
import { lockDatabase } from "../src/lib/tenant/provision";
import { closeAll, forEachOrg, ORG_USAGE, orgScope } from "./org-scope";

// pnpm migrate --control: apply the control plane's migrations (drizzle-control/) to CONTROL_DATABASE_URL, and take
// CONNECT on it from PUBLIC so no organization's role reaches it.
// pnpm migrate [--org <slug> | --all-orgs]: apply the workspace's migrations (drizzle/) to each organization's own
// database, each migration once, in order. Without either flag it migrates the only organization there is.
const args = process.argv.slice(2);
if (!process.env.CONTROL_DATABASE_URL) {
  console.error(`usage: CONTROL_DATABASE_URL=... pnpm migrate --control | ${ORG_USAGE}`);
  process.exit(2);
}
let failed = 0;
try {
  if (args.includes("--control")) {
    const pool = new Pool({ connectionString: process.env.CONTROL_DATABASE_URL, max: 1 });
    try {
      await migrate(drizzle(pool), { migrationsFolder: "drizzle-control" });
      await lockDatabase(process.env.CONTROL_DATABASE_URL);
      console.log("control plane: migrations applied");
    } finally {
      await pool.end();
    }
  } else {
    const orgs = await orgScope(args).orgs();
    failed = await forEachOrg(orgs, async (org, db) => {
      await migrate(db, { migrationsFolder: "drizzle" });
      console.log(`${org.slug}: migrations applied`);
    });
  }
} catch (e) {
  failed += 1;
  console.error(e instanceof Error ? e.message : String(e));
} finally {
  await closeAll();
}
process.exit(failed ? 1 : 0);
