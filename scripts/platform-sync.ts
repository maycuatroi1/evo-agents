import { closeControlDb, controlDb } from "../src/db/control/client";
import { bindProviderAccounts, putDlpPolicy, template, type ProviderAccountPreset } from "../src/lib/platform/approve";
import type { DlpPolicy } from "../src/lib/platform/hub-admin";
import { platformHubFrom } from "../src/lib/platform/hub-admin";
import { pgDirectory } from "../src/lib/tenant/directory";
import { masterKeysFrom } from "../src/lib/tenant/keys";
import { markDone } from "../src/lib/tenant/provision";

// pnpm platform:sync: give the organizations approved before what an approval gives now. Each active organization's
// hub project is bound to the platform's provider accounts (presets/saas/provider-accounts.json) and gets the DLP
// policy of presets/saas/dlp-policy.json again, the older kinds alone on a hub that refuses the newer ones. Safe to
// run again. No secret is read or printed.
if (!process.env.CONTROL_DATABASE_URL) {
  console.error("usage: CONTROL_DATABASE_URL=... PLATFORM_MASTER_KEY=... HUB_URL=... HUB_ADMIN_TOKEN=... SAAS_WORKER_ID=... pnpm platform:sync");
  process.exit(2);
}

let code = 0;
try {
  const control = controlDb();
  const { hub } = platformHubFrom();
  for (const org of await pgDirectory(control, masterKeysFrom()).withStatus(["active"])) {
    if (!org.hubProject) continue;
    try {
      const policy = await putDlpPolicy(hub, org.hubProject, await template<DlpPolicy>({}, "dlp-policy.json", org.slug));
      const bound = await bindProviderAccounts(hub, org.hubProject, await template<ProviderAccountPreset>({}, "provider-accounts.json", org.slug));
      const [row] = await control.query.orgs.findMany({ where: (o, { eq }) => eq(o.slug, org.slug), columns: { provisioned: true } });
      if (!row?.provisioned.includes("models")) await markDone(control, org.slug, "models");
      console.log(`${org.slug}: DLP kinds ${policy.kinds.join(", ")}; provider accounts ${bound.join(", ") || "bound already"}`);
    } catch (e) {
      code = 1;
      console.error(`${org.slug}: ${e instanceof Error ? e.message : String(e)}`);
    }
  }
} finally {
  await closeControlDb();
}
process.exit(code);
