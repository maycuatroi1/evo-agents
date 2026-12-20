"use client";

import { Boxes, Building2, CircleCheck, GitBranch, GitMerge, Globe, Hourglass, TimerReset, User, Variable } from "lucide-react";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { type ReactNode, useCallback } from "react";

import { Tag } from "@/components/data/identifier";
import { When } from "@/components/data/when";
import { Badge } from "@/components/ui/badge";
import { credentialHref } from "@/lib/credential-href";

import type { Secret, SecretKind } from "./queries";
import { type SecretState, sharedWith } from "./secret-rows";

const KIND_ICONS: Record<SecretKind, typeof Variable> = { env: Variable, git: GitBranch, forge: GitMerge };

export function SecretKindBadge({ kind }: { kind: SecretKind }) {
  const t = useTranslations("secrets.kind");
  const Icon = KIND_ICONS[kind];
  return (
    <Tag data-kind={kind} data-testid="secret-kind-badge">
      <Icon aria-hidden="true" />
      {t(kind)}
    </Tag>
  );
}

const MONO = (chunks: ReactNode) => <span className="font-mono">{chunks}</span>;
const PLAIN = (chunks: string) => chunks;

export function useTarget() {
  const t = useTranslations("secrets");
  return useCallback(
    (secret: Secret): { text: string; shown: ReactNode } => {
      if (secret.kind === "env") return { text: secret.env_var ?? "", shown: MONO(secret.env_var ?? "") };
      if (secret.kind === "forge") {
        const prefix = { prefix: secret.url_prefix ?? "" };
        return { text: t.markup("forgeTarget", { ...prefix, code: PLAIN }), shown: t.rich("forgeTarget", { ...prefix, code: MONO }) };
      }
      const values = { prefix: secret.url_prefix ?? "", user: secret.username ?? "" };
      return { text: t.markup("gitTarget", { ...values, code: PLAIN }), shown: t.rich("gitTarget", { ...values, code: MONO }) };
    },
    [t],
  );
}

export function SecretName({ secret, target }: { secret: Secret; target: { text: string; shown: ReactNode } }) {
  return (
    <span className="flex min-w-48 flex-col gap-px">
      <Link
        href={credentialHref(secret.name)}
        className="font-mono text-[13px] font-medium [overflow-wrap:anywhere] text-foreground transition-colors hover:text-brand"
        data-secret-name={secret.name}
        data-testid="secret-name"
      >
        {secret.name}
      </Link>
      <span className="text-xs text-fg-subtle [overflow-wrap:anywhere]" title={target.text} data-testid="secret-target">
        {target.shown}
      </span>
    </span>
  );
}

const STATE_BADGE = {
  expired: { variant: "destructive", icon: Hourglass },
  endsSoon: { variant: "warning", icon: TimerReset },
  ready: { variant: "success", icon: CircleCheck },
} as const;

export function SecretStateCell({ secret, state }: { secret: Secret; state: SecretState | null }) {
  const t = useTranslations("secrets");
  const badge = state ? STATE_BADGE[state] : null;
  return (
    <span className="inline-flex flex-col items-end gap-1" data-testid="secret-state" data-state={state ?? undefined}>
      {badge && state ? (
        <Badge variant={badge.variant}>
          <badge.icon aria-hidden="true" />
          {t(`state.${state}`)}
        </Badge>
      ) : null}
      <span className="text-xs text-fg-subtle">{secret.expires_at ? <When value={secret.expires_at} short /> : t("never")}</span>
    </span>
  );
}

export function RunsOn({ secret }: { secret: Secret }) {
  const t = useTranslations("secrets");
  if (secret.kind === "forge") return <span className="text-xs text-muted-foreground">{t("hubOnly")}</span>;
  if (secret.workers.length === 0 && secret.pools.length === 0) return <span className="text-xs text-muted-foreground">{t("anyWorker")}</span>;
  return (
    <ul className="flex flex-wrap gap-1" aria-label={t("columns.runsOn")} data-testid="secret-runs-on">
      {[...secret.workers].sort().map((worker) => (
        <li key={`worker:${worker}`}>
          <Tag className="font-mono">{worker}</Tag>
        </li>
      ))}
      {[...secret.pools].sort().map((pool) => (
        <li key={`pool:${pool}`}>
          <Tag className="font-mono" title={t("poolTitle", { name: pool })} data-testid="secret-pool">
            <Boxes aria-hidden="true" />
            <span className="sr-only">{t("pool")}</span>
            {pool}
          </Tag>
        </li>
      ))}
    </ul>
  );
}

const GRANTEE_ICONS = { user: User, unit: Building2, all: Globe };

export function SharedWith({ secret }: { secret: Secret }) {
  const t = useTranslations("secrets");
  const grantees = sharedWith(secret);
  if (grantees.length === 0) return <span className="text-xs text-fg-subtle">{t("notShared")}</span>;
  return (
    <ul className="flex flex-wrap gap-1" aria-label={t("columns.sharedWith")} data-testid="secret-shared-with">
      {grantees.map((grantee) => {
        const Icon = GRANTEE_ICONS[grantee.kind];
        const name = grantee.kind === "all" ? t("everyone") : grantee.name;
        return (
          <li key={grantee.kind === "all" ? "all" : `${grantee.kind}:${grantee.name}`}>
            <Tag title={t(`grantee.${grantee.kind}`, { name })}>
              <Icon aria-hidden="true" />
              {name}
            </Tag>
          </li>
        );
      })}
    </ul>
  );
}
