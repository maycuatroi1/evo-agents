import type { BrowserIdentity, Worker } from "./queries";

export const IDENTITY_NAME = /^[a-z0-9][a-z0-9._-]{0,63}$/;
export const DOMAIN = /^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*$/i;

export function parseDomains(text: string): string[] {
  const seen = new Set<string>();
  for (const part of text.split(/[\s,]+/)) {
    const domain = part.trim().toLowerCase();
    if (domain) seen.add(domain);
  }
  return [...seen];
}

export function domainsEdit(current: readonly string[], text: string): { add: string[]; remove: string[]; invalid: string[] } {
  const wanted = parseDomains(text);
  return {
    add: wanted.filter((domain) => !current.includes(domain)),
    remove: current.filter((domain) => !wanted.includes(domain)),
    invalid: wanted.filter((domain) => !DOMAIN.test(domain)),
  };
}

export function validLoginUrl(text: string): boolean {
  try {
    const url = new URL(text);
    return (url.protocol === "https:" || url.protocol === "http:") && url.hostname !== "";
  } catch {
    return false;
  }
}

export function browserWorkers(workers: readonly Worker[], project: string, login: string | null): Worker[] {
  const usable = workers.filter(
    (worker) => worker.status !== "revoked" && (worker.features ?? []).includes("browser") && (worker.owner === login || worker.projects.includes(project)),
  );
  const rank = (worker: Worker) => (worker.owner === login ? 0 : 1);
  return usable.sort((a, b) => rank(a) - rank(b) || a.name.localeCompare(b.name));
}

export function canLogin(identity: Pick<BrowserIdentity, "status" | "held_by_run">): boolean {
  return identity.status !== "disabled" && identity.held_by_run === null;
}
