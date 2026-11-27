import type { Db } from "@/db/client";
import { opsIdentity } from "../kg/ops";
import { summarize, syncProjects } from "./hub-sync";
import { audit, membersByProject, type Actor } from "./store";

export interface SyncOutcome {
  result: "ok" | "warn" | "bad" | "off";
  target: string;
  changed: number;
  failed: number;
}

/** Bring the hub grants of every brand space's project in step with the app roles, as the ops identity, and write the
 * outcome to the audit log. "off" when the app has no EVO_HUB_TOKEN: nothing is sent to the hub. `quiet` leaves out
 * of the log a sync that changed nothing, as the one of each sign-in. */
export async function syncHubGrants(db: Db, by: SyncActor, opts: { quiet?: boolean } = {}): Promise<SyncOutcome> {
  let ops;
  try {
    ops = await opsIdentity();
  } catch {
    ops = undefined;
  }
  if (ops === null) return { result: "off", target: "no ops identity (EVO_HUB_TOKEN)", changed: 0, failed: 0 };
  let outcome: Omit<SyncOutcome, "result"> & { result: "ok" | "warn" | "bad" };
  if (ops) {
    const { members, projects } = await membersByProject(db);
    outcome = summarize(await syncProjects(ops, members, projects));
  } else {
    outcome = { target: "the hub did not answer whoami for the ops identity", result: "bad", changed: 0, failed: 1 };
  }
  if (opts.quiet && outcome.result === "ok" && outcome.changed === 0) return outcome;
  await audit(db, { actor: by, category: "access", action: "hub.sync", target: outcome.target, result: outcome.result });
  return outcome;
}

/** Who a sync is written in the log for: the admin who made the change, or the IdP at a sign-in. */
export type SyncActor = Pick<Actor, "login" | "name">;

/** The IdP, the actor of the changes a sign-in makes. */
export const IDP: SyncActor = { login: "idp", name: "IdP sync" };

/** The sync after a change: the change stands whatever the hub answers. */
export async function syncAfter(db: Db, by: SyncActor, opts: { quiet?: boolean } = {}): Promise<SyncOutcome> {
  try {
    return await syncHubGrants(db, by, opts);
  } catch {
    return { result: "bad", target: "hub sync failed", changed: 0, failed: 1 };
  }
}
