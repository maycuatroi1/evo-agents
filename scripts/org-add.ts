import { sql } from "drizzle-orm";
import { closeControlDb, controlDb } from "../src/db/control/client";
import { orgs } from "../src/db/control/schema";
import { ORG_STATUSES, SLUG, type OrgStatus } from "../src/lib/tenant/host";

// pnpm org:add <slug> --name <name> --bucket <bucket> --hub-app <app> [--hub-project <project>] [--status <status>]:
// add an organization to the control plane's directory, or update the one with that slug, pointing it at a database
// that already exists (ORG_DATABASE_URL, read from the environment and never printed) and a bucket the platform's S3
// keys reach. The status is active unless given. Run `pnpm migrate --org <slug>` next for a new database.
const args = process.argv.slice(2);
const slug = args.find((a, i) => !a.startsWith("--") && !args[i - 1]?.startsWith("--"));
const flag = (name: string) => {
  const at = args.indexOf(`--${name}`);
  return at >= 0 ? args[at + 1]?.trim() || undefined : undefined;
};
const name = flag("name");
const bucket = flag("bucket");
const hubApp = flag("hub-app");
const hubProject = flag("hub-project") ?? null;
const status = (flag("status") ?? "active") as OrgStatus;
const databaseUrl = process.env.ORG_DATABASE_URL;
if (!slug || !SLUG.test(slug) || !name || !bucket || !hubApp || !ORG_STATUSES.includes(status) || !databaseUrl || !process.env.CONTROL_DATABASE_URL) {
  console.error(
    "usage: CONTROL_DATABASE_URL=... ORG_DATABASE_URL=... pnpm org:add <slug> --name <name> --bucket <bucket> --hub-app <app> " +
      `[--hub-project <project>] [--status ${ORG_STATUSES.join("|")}]`,
  );
  process.exit(2);
}
try {
  const row = { slug, name, status, databaseUrl, bucket, hubApp, hubProject };
  await controlDb()
    .insert(orgs)
    .values(row)
    .onConflictDoUpdate({ target: orgs.slug, set: { ...row, updatedAt: sql`now()` } });
  console.log(`${slug}: ${status}, bucket ${bucket}, hub app ${hubApp}${hubProject ? `, hub project ${hubProject}` : ""}`);
} finally {
  await closeControlDb();
}
