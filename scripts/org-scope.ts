import { closeControlDb, controlDb } from "../src/db/control/client";
import { orgDb, type Db } from "../src/db/client";
import { orgPools } from "../src/db/pools";
import { runInOrg, type Org } from "../src/lib/tenant/context";
import { pgDirectory } from "../src/lib/tenant/directory";
import { SERVED, singleOrgOf } from "../src/lib/tenant/host";

// Which organizations a script runs for, read from the control plane (CONTROL_DATABASE_URL): `--org <slug>` names one
// in any status, `--all-orgs` takes every organization a subdomain serves (waiting for approval or active), and
// neither takes the only one there is, so a deployment of one organization runs its scripts as before. Each runs
// inside the organization's context, on its own database. No URL is printed.

export interface OrgScope {
  /** The arguments left once --org <slug> and --all-orgs are taken out. */
  rest: string[];
  /** The organizations to run for, in slug order. */
  orgs(): Promise<Org[]>;
}

export const ORG_USAGE = "--org <slug> | --all-orgs";

export function orgScope(argv: string[]): OrgScope {
  const at = argv.indexOf("--org");
  const slug = at >= 0 ? argv[at + 1] : undefined;
  const all = argv.includes("--all-orgs");
  const rest = argv.filter((a, i) => a !== "--all-orgs" && i !== at && !(at >= 0 && i === at + 1));
  return {
    rest,
    async orgs() {
      if (at >= 0 && (!slug || slug.startsWith("--"))) throw new Error(`--org takes a slug (${ORG_USAGE})`);
      if (slug && all) throw new Error(`give one of ${ORG_USAGE}`);
      const dir = pgDirectory(controlDb());
      // A private installation runs its scripts for its one organization (WORKSPACE_SINGLE_ORG) unless told otherwise.
      if (!slug && !all && singleOrgOf()) {
        const only = await dir.bySlug(singleOrgOf()!);
        if (!only) throw new Error(`${singleOrgOf()}: no such organization in the control plane (pnpm org:import)`);
        return [only];
      }
      if (slug) {
        const org = await dir.bySlug(slug);
        if (!org) throw new Error(`${slug}: no such organization in the control plane`);
        return [org];
      }
      const served = await dir.withStatus(SERVED);
      if (all || served.length <= 1) return served;
      throw new Error(`${served.length} organizations: give ${ORG_USAGE}`);
    },
  };
}

/** Run `work` for each organization in its context, one after another; returns how many failed. A failure is printed
 * with the organization's slug and does not stop the others. */
export async function forEachOrg(orgs: Org[], work: (org: Org, db: Db) => Promise<void>): Promise<number> {
  let failed = 0;
  for (const org of orgs) {
    try {
      await runInOrg(org, () => work(org, orgDb(org)));
    } catch (e) {
      failed += 1;
      console.error(`${org.slug}: ${e instanceof Error ? e.message : String(e)}`);
    }
  }
  return failed;
}

/** Close every pool the script opened, the organizations' and the control plane's. */
export async function closeAll(): Promise<void> {
  await orgPools().close();
  await closeControlDb();
}
