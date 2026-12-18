"use client";

import { ArrowLeft, Trash2 } from "lucide-react";
import Link from "next/link";
import { useTranslations } from "next-intl";

import { When } from "@/components/data/when";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";

import type { Secret } from "./queries";

export function SecretSummary({ secret, onDelete }: { secret: Secret; onDelete: () => void }) {
  const t = useTranslations("secrets.summary");
  const list = (items: readonly string[]) => (items.length > 0 ? items.join(", ") : t("none"));
  return (
    <div className="flex flex-col gap-6" data-testid="secret-summary" data-credential={secret.name}>
      <div className="flex flex-wrap items-center gap-3">
        <Button asChild variant="ghost" size="sm">
          <Link href="/credentials">
            <ArrowLeft aria-hidden="true" />
            {t("back")}
          </Link>
        </Button>
        <h1 className="font-mono text-lg font-semibold [overflow-wrap:anywhere]">{secret.name}</h1>
        <Badge variant="outline">{secret.kind}</Badge>
        <Button variant="outline" size="sm" className="ml-auto hover:text-danger" onClick={onDelete} data-testid="credential-delete">
          <Trash2 aria-hidden="true" />
          {t("delete")}
        </Button>
      </div>
      <p className="text-sm">
        {secret.env_var && secret.projects.length > 0
          ? t("runsGet", { variable: secret.env_var, projects: secret.projects.join(", ") })
          : secret.url_prefix
            ? t("gitFor", { prefix: secret.url_prefix })
            : t("unbound")}
      </p>
      <dl className="grid gap-1 text-sm sm:grid-cols-[8rem_1fr]">
        <dt className="text-muted-foreground">{t("projects")}</dt>
        <dd>{list(secret.projects)}</dd>
        <dt className="text-muted-foreground">{t("workers")}</dt>
        <dd>{secret.workers.length > 0 ? secret.workers.join(", ") : t("anyWorker")}</dd>
        <dt className="text-muted-foreground">{t("pools")}</dt>
        <dd>{list(secret.pools)}</dd>
        <dt className="text-muted-foreground">{t("ends")}</dt>
        <dd>{secret.expires_at ? <When value={secret.expires_at} /> : t("never")}</dd>
        <dt className="text-muted-foreground">{t("updated")}</dt>
        <dd>
          <When value={secret.updated_at} />
        </dd>
      </dl>
    </div>
  );
}
