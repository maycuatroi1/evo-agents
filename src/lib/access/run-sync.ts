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
 * outcome to the audit log. "off" when the app has no EVO_HUB_TOKEN: nothing is sent to the hub. */
export async function syncHubGrants(db: Db, by: Actor): Promise<SyncOutcome> {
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
  await audit(db, { actor: by, category: "access", action: "hub.sync", target: outcome.target, result: outcome.result });
  return outcome;
}

/** The sync after a change an admin made: the change stands whatever the hub answers. */
export async function syncAfter(db: Db, by: Actor): Promise<SyncOutcome> {
  try {
    return await syncHubGrants(db, by);
  } catch {
    return { result: "bad", target: "hub sync failed", changed: 0, failed: 1 };
  }
}
