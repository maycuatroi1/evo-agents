import { endsSoon } from "@/components/sharing/model";

import { isExpired } from "./model";
import type { Secret, SecretKind } from "./queries";

export type SecretState = "expired" | "endsSoon" | "ready";

export const secretState = (secret: Pick<Secret, "expires_at">, now: number): SecretState =>
  isExpired(secret, now) ? "expired" : endsSoon(secret, now) ? "endsSoon" : "ready";

export const needsValue = (secret: Pick<Secret, "expires_at">, now: number) => secretState(secret, now) !== "ready";

export type SecretFilters = { kind: SecretKind | "all"; project: string; needsValue: boolean };

export const NO_FILTERS: SecretFilters = { kind: "all", project: "", needsValue: false };

export const PERSONAL = "";

export function filterSecrets(secrets: readonly Secret[], filters: SecretFilters, now: number): Secret[] {
  return secrets.filter(
    (secret) =>
      (filters.kind === "all" || secret.kind === filters.kind) &&
      (!filters.project || secret.projects.includes(filters.project)) &&
      (!filters.needsValue || needsValue(secret, now)),
  );
}

export type SecretGroup = { key: string; projects: string[]; secrets: Secret[] };

export function groupSecrets(secrets: readonly Secret[]): SecretGroup[] {
  const groups = new Map<string, SecretGroup>();
  for (const secret of secrets) {
    const projects = [...secret.projects].sort();
    const key = projects.join(",");
    const group = groups.get(key) ?? { key, projects, secrets: [] };
    group.secrets.push(secret);
    groups.set(key, group);
  }
  return [...groups.values()].sort((a, b) => (a.key === PERSONAL ? 1 : 0) - (b.key === PERSONAL ? 1 : 0) || a.key.localeCompare(b.key));
}

export const secretProjects = (secrets: readonly Secret[]) => [...new Set(secrets.flatMap((secret) => secret.projects))].sort();

export type Grantee = { kind: "user" | "unit"; name: string } | { kind: "all" };

export function sharedWith(secret: Pick<Secret, "shares">): Grantee[] {
  const seen = new Set<string>();
  const grantees: Grantee[] = [];
  for (const share of secret.shares) {
    if (share.revoked_at !== null) continue;
    const grantee: Grantee = share.grantee_kind === "all" || !share.grantee ? { kind: "all" } : { kind: share.grantee_kind, name: share.grantee };
    const id = grantee.kind === "all" ? "all" : `${grantee.kind}:${grantee.name}`;
    if (seen.has(id)) continue;
    seen.add(id);
    grantees.push(grantee);
  }
  return grantees;
}
