import { controlDb } from "@/db/control/client";
import { orgBaseUrl } from "../auth/keys";
import { config } from "../config";
import { directory } from "../tenant/directory";
import { provisionDeps } from "../tenant/provision-env";
import type { ApproveDeps } from "./approve";
import { platformHubFrom } from "./hub-admin";

/** The approval's dependencies from the environment: provisioning's, and the platform's hub client with its admin
 * token. Built by the console's routes on the root domain alone. */
export async function approveDeps(): Promise<ApproveDeps> {
  const dir = await directory();
  const { hub, workerId } = platformHubFrom();
  return { provision: provisionDeps(), hub, workerId, orgUrl: (slug) => orgBaseUrl({ slug }, config()), forget: (slug) => dir.forget(slug) };
}

/** The suspension's dependencies: the control plane and the platform's hub client. */
export async function suspendDeps() {
  const dir = await directory();
  return { control: controlDb(), hub: platformHubFrom().hub, forget: (slug: string) => dir.forget(slug) };
}
