import { runInOrg, type Org } from "./context";
import { SERVED } from "./host";

// How a background worker serves every organization: one round goes over the organizations the directory lists,
// running its work for each inside that organization's context, so db() and bucket() reach that organization alone.
// One organization's failure is logged by slug and does not stop the others.

export type EachOrg = (work: (org: Org) => Promise<unknown>) => Promise<void>;

/** Go over the organizations `list` returns, one after another. */
export function eachOrgOf(list: () => Promise<Org[]>, log: (line: string) => void = console.error): EachOrg {
  return async (work) => {
    let orgs: Org[];
    try {
      orgs = await list();
    } catch (e) {
      log(`organizations: ${e instanceof Error ? e.message : "the directory could not be read"}`);
      return;
    }
    for (const org of orgs) {
      try {
        await runInOrg(org, () => work(org));
      } catch (e) {
        log(`${org.slug}: ${e instanceof Error ? e.message : "failed"}`);
      }
    }
  };
}

/** Every organization a subdomain serves, read from the control plane at each round. */
export function eachServedOrg(): EachOrg {
  return eachOrgOf(async () => {
    const { directory } = await import("./directory");
    return (await directory()).withStatus(SERVED);
  });
}
