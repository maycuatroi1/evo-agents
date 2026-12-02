import { eq, sql } from "drizzle-orm";
import { closeControlDb, controlDb } from "../src/db/control/client";
import { orgs } from "../src/db/control/schema";
import { dataKeyStale, masterKeysFrom, unwrapDataKey, wrapDataKey } from "../src/lib/tenant/keys";

// pnpm org:rekey: after a rotation of the platform's master key (the new one in PLATFORM_MASTER_KEY, the old one in
// PLATFORM_MASTER_KEY_PREVIOUS), wrap every organization's data key again under the new one. The organizations'
// secrets stay sealed under their data keys, which do not change. Once it reports nothing left, the previous key can go.
if (!process.env.CONTROL_DATABASE_URL) {
  console.error("usage: CONTROL_DATABASE_URL=... PLATFORM_MASTER_KEY=... PLATFORM_MASTER_KEY_PREVIOUS=... pnpm org:rekey");
  process.exit(2);
}
let failed = 0;
try {
  const master = masterKeysFrom();
  const control = controlDb();
  const rows = await control.select({ id: orgs.id, slug: orgs.slug, dataKey: orgs.dataKey }).from(orgs).orderBy(orgs.slug);
  let rewrapped = 0;
  for (const r of rows) {
    if (!r.dataKey || !dataKeyStale(master, r.dataKey)) continue;
    try {
      const key = unwrapDataKey(master, r.id, r.dataKey);
      await control.update(orgs).set({ dataKey: wrapDataKey(master, r.id, key), updatedAt: sql`now()` }).where(eq(orgs.id, r.id));
      rewrapped += 1;
    } catch (e) {
      failed += 1;
      console.error(`${r.slug}: ${e instanceof Error ? e.message : String(e)}`);
    }
  }
  console.log(`${rewrapped} organization key(s) wrapped again, ${failed} left`);
} finally {
  await closeControlDb();
}
process.exit(failed ? 1 : 0);
