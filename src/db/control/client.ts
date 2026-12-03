import { drizzle } from "drizzle-orm/node-postgres";
import { Pool } from "pg";
import * as schema from "./schema";

// The control plane's connection: a small pool of its own, never an organization's database.
const g = globalThis as unknown as { __wsControlPool?: Pool };

export function controlDb(url = process.env.CONTROL_DATABASE_URL) {
  if (!url) throw new Error("missing environment variable CONTROL_DATABASE_URL");
  g.__wsControlPool ??= new Pool({ connectionString: url, max: 3, idleTimeoutMillis: 30_000, allowExitOnIdle: true });
  return drizzle(g.__wsControlPool, { schema });
}

export type ControlDb = ReturnType<typeof controlDb>;

/** Close the control plane's pool (scripts, on their way out). */
export async function closeControlDb(): Promise<void> {
  const p = g.__wsControlPool;
  g.__wsControlPool = undefined;
  await p?.end();
}
