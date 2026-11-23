import { drizzle } from "drizzle-orm/node-postgres";
import { Pool } from "pg";
import { config } from "@/lib/config";
import * as schema from "./schema";

const g = globalThis as unknown as { __wsPool?: Pool };

export function db() {
  g.__wsPool ??= new Pool({ connectionString: config().databaseUrl, max: 10 });
  return drizzle(g.__wsPool, { schema });
}

export type Db = ReturnType<typeof db>;
