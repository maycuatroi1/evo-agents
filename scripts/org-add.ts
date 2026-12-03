import { sql } from "drizzle-orm";
import { closeControlDb, controlDb } from "../src/db/control/client";
import { orgs } from "../src/db/control/schema";
import { ORG_STATUSES, SLUG, type OrgStatus } from "../src/lib/tenant/host";
import { masterKeysFrom } from "../src/lib/tenant/keys";
import { setOrgSecrets } from "../src/lib/tenant/provision";

// pnpm org:add <slug> --name <name> --bucket <bucket> --hub-app <app> [--hub-project <project>] [--status <status>]:
// add an organization to the control plane's directory, or update the one with that slug, pointing it at a database
// that already exists (ORG_DATABASE_URL) and a bucket the platform's S3 keys reach. ORG_HUB_APP_SECRET and
// ORG_WEBHOOK_SECRET, when set, are the organization's hub app and webhook secrets. Every secret is read from the
// environment, sealed under the organization's key and never printed. The status is active unless given. Run
// `pnpm migrate --org <slug>` next for a new database. A new organization is better made with `pnpm org:provision`.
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
    "usage: CONTROL_DATABASE_URL=... PLATFORM_MASTER_KEY=... ORG_DATABASE_URL=... [ORG_HUB_APP_SECRET=...] [ORG_WEBHOOK_SECRET=...] " +
      `pnpm org:add <slug> --name <name> --bucket <bucket> --hub-app <app> [--hub-project <project>] [--status ${ORG_STATUSES.join("|")}]`,
  );
  process.exit(2);
}
try {
  const control = controlDb();
  const row = { slug, name, status, bucket, hubApp, hubProject };
  await control
    .insert(orgs)
    .values(row)
    .onConflictDoUpdate({ target: orgs.slug, set: { ...row, updatedAt: sql`now()` } });
  await setOrgSecrets(control, masterKeysFrom(), slug, {
    databaseUrl,
    ...(process.env.ORG_HUB_APP_SECRET ? { hubAppSecret: process.env.ORG_HUB_APP_SECRET } : {}),
    ...(process.env.ORG_WEBHOOK_SECRET ? { webhookSecret: process.env.ORG_WEBHOOK_SECRET } : {}),
  });
  console.log(`${slug}: ${status}, bucket ${bucket}, hub app ${hubApp}${hubProject ? `, hub project ${hubProject}` : ""}`);
} finally {
  await closeControlDb();
}
