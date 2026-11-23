import { drizzle } from "drizzle-orm/node-postgres";
import { migrate } from "drizzle-orm/node-postgres/migrator";
import { Pool } from "pg";

// pnpm migrate: apply the SQL migrations under drizzle/ to DATABASE_URL, each once, in order.
const url = process.env.DATABASE_URL;
if (!url) {
  console.error("usage: DATABASE_URL=... pnpm migrate");
  process.exit(2);
}
const pool = new Pool({ connectionString: url });
await migrate(drizzle(pool), { migrationsFolder: "drizzle" });
console.log("migrations applied");
await pool.end();
