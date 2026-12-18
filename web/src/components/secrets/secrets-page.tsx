"use client";

import { ChevronRight, LockKeyhole, Plus } from "lucide-react";
import { useTranslations } from "next-intl";
import { type ReactNode, useCallback, useEffect, useMemo, useState } from "react";

import { ConfirmAction } from "@/components/admin/confirm-action";
import { DataCard } from "@/components/data/data-card";
import { notify, notifyFailure } from "@/components/feedback/toast";
import { PageHeader } from "@/components/shell/page-header";
import { QueryView, useHubQuery } from "@/components/states/query-view";
import { EmptyState, TableSkeleton } from "@/components/states/states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { useNow } from "@/hooks/use-now";
import { browserApi } from "@/lib/api/browser";
import type { ApiErrorInfo } from "@/lib/api/errors";
import { cn } from "@/lib/utils";

import { useDeleteSecret, useSecretFailure } from "./hooks";
import { type Secret, secretsQuery } from "./queries";
import { SecretDialog } from "./secret-dialog";
import { SecretFilters } from "./secret-filters";
import { filterSecrets, groupSecrets, NO_FILTERS, PERSONAL, type SecretGroup, secretProjects } from "./secret-rows";
import { SecretSharing } from "./secret-sharing";
import { type SecretActions, SecretsTable } from "./secrets-table";

function GroupSection({ group, now, ...actions }: { group: SecretGroup; now: number | null } & SecretActions) {
  const t = useTranslations("secrets.groups");
  const personal = group.key === PERSONAL;
  const [open, setOpen] = useState(!personal);
  const title = personal ? t("personal") : group.projects.join(", ");
  const id = `secrets-group-${personal ? "personal" : group.key}`;
  return (
    <section aria-labelledby={id} className="flex flex-col gap-2" data-testid="secrets-group" data-group={personal ? "personal" : group.key}>
      <h3 id={id} className="text-sm font-semibold">
        <button
          type="button"
          aria-expanded={open}
          onClick={() => setOpen((value) => !value)}
          className="inline-flex items-center gap-1.5 text-left [overflow-wrap:anywhere]"
          data-testid="secrets-group-toggle"
        >
          <ChevronRight aria-hidden="true" className={cn("size-4 shrink-0 transition-transform", open && "rotate-90")} />
          {title}
          <Badge variant="secondary">{group.secrets.length}</Badge>
        </button>
      </h3>
      {open ? (
        <DataCard>
          <SecretsTable secrets={group.secrets} now={now} caption={t("caption", { name: title })} {...actions} />
        </DataCard>
      ) : null}
    </section>
  );
}

function SecretGroups({ secrets, now, ...actions }: { secrets: Secret[]; now: number | null } & SecretActions) {
  const t = useTranslations("secrets");
  const [filters, setFilters] = useState(NO_FILTERS);
  const projects = useMemo(() => secretProjects(secrets), [secrets]);
  const groups = useMemo(() => groupSecrets(now === null ? secrets : filterSecrets(secrets, filters, now)), [secrets, filters, now]);
  return (
    <section aria-labelledby="secrets-list-title" className="flex flex-col gap-4">
      <h2 id="secrets-list-title" className="sr-only">
        {t("caption")}
      </h2>
      <SecretFilters filters={filters} projects={projects} onChange={setFilters} />
      <div className="flex flex-col gap-6" data-testid="secrets-table">
        {groups.length === 0 ? (
          <p className="rounded-md border border-dashed px-3 py-4 text-sm text-fg-subtle" data-testid="secrets-filter-none">
            {t("filters.none")}
          </p>
        ) : (
          groups.map((group) => <GroupSection key={group.key || "personal"} group={group} now={now} {...actions} />)
        )}
      </div>
    </section>
  );
}

function DeleteSecret({ secret, open, onOpenChange }: { secret: Secret | null; open: boolean; onOpenChange: (open: boolean) => void }) {
  const t = useTranslations("secrets.deleteDialog");
  const failure = useSecretFailure();
  const write = useDeleteSecret();
  const { reset } = write;
  useEffect(() => {
    if (open) reset();
  }, [open, reset]);

  const confirm = async () => {
    if (!secret) return;
    try {
      await write.mutateAsync(secret.name);
    } catch (error) {
      const failed = failure(error, { 404: t("notFound") });
      if (failed.status === 404) {
        onOpenChange(false); // nothing left to delete: say so in a toast, over the reloaded list
        notifyFailure(t("failed", { name: secret.name }), failed);
      }
      return; // anything else is shown in the dialog, which stays open
    }
    onOpenChange(false);
    notify({ tone: "success", text: t("success", { name: secret.name }), description: t("successText") });
  };

  const error = write.isError && open ? failure(write.error, { 404: t("notFound") }) : null;
  return (
    <ConfirmAction
      open={open}
      onOpenChange={onOpenChange}
      title={secret ? t("title", { name: secret.name }) : ""}
      description={
        <>
          <p>{t("leases")}</p>
          <p>{t("source")}</p>
          <p>{t("audit")}</p>
        </>
      }
      confirmLabel={t("confirm")}
      pendingLabel={t("pending")}
      cancelLabel={t("cancel")}
      pending={write.isPending}
      error={error}
      onConfirm={() => void confirm()}
      testId="delete-secret-dialog"
    />
  );
}

export function SecretsPage({
  initialError,
  embedded = false,
  now: fixedNow,
  hidden,
  actionsOf,
}: {
  initialError: ApiErrorInfo | null;
  embedded?: boolean;
  now?: number;
  hidden?: ReadonlySet<string>;
  actionsOf?: (name: string) => ReactNode;
}) {
  const t = useTranslations("secrets");
  const ticking = useNow(fixedNow === undefined);
  const now = fixedNow ?? ticking;
  const state = useHubQuery(secretsQuery(browserApi), initialError);
  const [editing, setEditing] = useState<{ open: boolean; secret: Secret | null }>({ open: false, secret: null });
  const [deleting, setDeleting] = useState<{ open: boolean; secret: Secret | null }>({ open: false, secret: null });
  const secrets = state.status === "success" ? state.data : null;
  const names = useMemo(() => (secrets ?? []).map((secret) => secret.name), [secrets]);

  const add = () => setEditing({ open: true, secret: null });
  const replace = useCallback((secret: Secret) => setEditing({ open: true, secret }), []);
  const remove = useCallback((secret: Secret) => setDeleting({ open: true, secret }), []);

  return (
    <>
      {embedded ? null : (
        <PageHeader
          title={t("title")}
          tags={secrets ? <Badge variant="secondary">{t("count", { count: secrets.length })}</Badge> : null}
          actions={
            <Button onClick={add} data-testid="secrets-add">
              <Plus aria-hidden="true" />
              {t("addButton")}
            </Button>
          }
          sub={secrets && secrets.length > 0 ? <span data-testid="secrets-list-summary">{t("listSummary", { count: secrets.length })}</span> : null}
        />
      )}
      <QueryView state={state} loading={<TableSkeleton rows={4} />}>
        {(list) => {
          const shown = hidden ? list.filter((secret) => !hidden.has(secret.name)) : list;
          return shown.length === 0 ? (
            <EmptyState
              icon={LockKeyhole}
              title={t("empty.title")}
              description={t.rich("empty.description", {
                code: (chunks) => <code className="rounded-xs bg-muted px-1 font-mono text-xs text-foreground">{chunks}</code>,
              })}
            >
              <Button onClick={add} data-testid="secrets-empty-add">
                <Plus aria-hidden="true" />
                {t("addButton")}
              </Button>
            </EmptyState>
          ) : (
            <div className="flex flex-col gap-8">
              <SecretGroups secrets={shown} now={now} onReplace={replace} onDelete={remove} actionsOf={actionsOf} />
              <SecretSharing secrets={list} />
            </div>
          );
        }}
      </QueryView>
      <SecretDialog
        open={editing.open}
        onOpenChange={(open) => setEditing((current) => ({ ...current, open }))}
        secret={editing.secret}
        taken={names}
        onSaved={notify}
      />
      <DeleteSecret
        secret={deleting.secret}
        open={deleting.open}
        onOpenChange={(open) => setDeleting((current) => ({ ...current, open }))}
      />
    </>
  );
}
