import { closeControlDb } from "../src/db/control/client";
import { ORG_STATUSES, SLUG, type OrgStatus } from "../src/lib/tenant/host";
import { provisionDeps } from "../src/lib/tenant/provision-env";
import { createOrg, provisionOrg } from "../src/lib/tenant/provision";

// pnpm org:provision <slug> --name <name> [--status <status>]: add an organization to the control plane (unless its
// slug is there) and provision it: its data key, its own database and role, the migrations, its own bucket and access
// key. Run it again after a failure: the steps done are kept and the rest are finished. The status of a new
// organization is active unless given; an existing one keeps its own. No secret is printed.
const args = process.argv.slice(2);
const slug = args.find((a, i) => !a.startsWith("--") && !args[i - 1]?.startsWith("--"));
const flag = (name: string) => {
  const at = args.indexOf(`--${name}`);
  return at >= 0 ? args[at + 1]?.trim() || undefined : undefined;
};
const name = flag("name");
const status = (flag("status") ?? "active") as OrgStatus;
if (!slug || !SLUG.test(slug) || !name || !ORG_STATUSES.includes(status)) {
  console.error(
    "usage: CONTROL_DATABASE_URL=... PROVISION_DATABASE_URL=... PLATFORM_MASTER_KEY=... S3_ENDPOINT=... S3_ACCESS_KEY_ID=... S3_SECRET_ACCESS_KEY=... " +
      `pnpm org:provision <slug> --name <name> [--status ${ORG_STATUSES.join("|")}]`,
  );
  process.exit(2);
}
let code = 0;
try {
  const deps = provisionDeps();
  const made = await createOrg(deps.control, { slug, name, status });
  const { ran, done } = await provisionOrg(deps, slug);
  console.log(`${slug}: ${made.created ? "added" : "already in the control plane"}; ran ${ran.join(", ") || "nothing"}; done ${done.join(", ")}`);
} catch (e) {
  code = 1;
  console.error(`${slug}: ${e instanceof Error ? e.message : String(e)} (run again to finish)`);
} finally {
  await closeControlDb();
}
process.exit(code);
