"use client";

import { useQuery } from "@tanstack/react-query";
import { LockKeyhole, ShieldX } from "lucide-react";
import { useTranslations } from "next-intl";
import { useId, useState } from "react";

import { DataCard } from "@/components/data/data-card";
import { PageHeader } from "@/components/shell/page-header";
import { QueryView } from "@/components/states/query-view";
import { EmptyState, NoResults, StatePanel, TableSkeleton } from "@/components/states/states";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { browserApi } from "@/lib/api/browser";
import { whoamiQuery } from "@/lib/queries";

import { CREDENTIAL_KINDS, CREDENTIAL_STATES, type CredentialParams, credentialsQuery } from "./data";
import { CredentialsTable } from "./credentials-table";
import { usePagedQuery } from "@/components/data/use-paged-query";

function paramsOf(form: FormData): CredentialParams {
  const read = (name: string) => String(form.get(name) ?? "").trim();
  const params: CredentialParams = {};
  if (read("owner")) params.owner = read("owner");
  if (read("project")) params.project = read("project");
  const kind = CREDENTIAL_KINDS.find((value) => value === read("kind"));
  if (kind) params.kind = kind;
  const state = CREDENTIAL_STATES.find((value) => value === read("state"));
  if (state) params.state = state;
  return params;
}

export function NoCredentialsAccess() {
  const t = useTranslations("admin.credentials");
  return <StatePanel icon={ShieldX} tone="warning" title={t("noAccessTitle")} description={t("noAccessDescription")} testId="credentials-no-access" />;
}

export function AdminCredentials() {
  const t = useTranslations("admin.credentials");
  const ids = useId();
  const { data: me, isPending } = useQuery(whoamiQuery(browserApi));
  const [params, setParams] = useState<CredentialParams>({});
  const [formKey, setFormKey] = useState(0);
  const admin = me?.admin === true;
  const { state, stale: busy } = usePagedQuery({ ...credentialsQuery(browserApi, params), enabled: admin });

  if (isPending) return <TableSkeleton rows={6} />;
  if (!admin || (state.status === "error" && state.error.status === 403)) {
    return (
      <>
        <PageHeader title={t("title")} />
        <NoCredentialsAccess />
      </>
    );
  }

  const hasFilters = Object.keys(params).length > 0;
  const clear = () => {
    setParams({});
    setFormKey((key) => key + 1);
  };

  return (
    <>
      <PageHeader title={t("title")} sub={t("note")} />
      <section aria-label={t("caption")}>
        <DataCard
          busy={busy}
          toolbar={
            <form
              key={formKey}
              data-testid="credential-filters"
              className="flex flex-wrap items-end gap-3 p-3"
              onSubmit={(event) => {
                event.preventDefault();
                setParams(paramsOf(new FormData(event.currentTarget)));
              }}
            >
              <label htmlFor={`${ids}-owner`} className="flex flex-col gap-1 text-xs text-muted-foreground">
                {t("owner")}
                <Input id={`${ids}-owner`} name="owner" defaultValue={params.owner} placeholder={t("ownerPlaceholder")} autoComplete="off" spellCheck={false} />
              </label>
              <label htmlFor={`${ids}-project`} className="flex flex-col gap-1 text-xs text-muted-foreground">
                {t("project")}
                <Input id={`${ids}-project`} name="project" defaultValue={params.project} placeholder={t("projectPlaceholder")} autoComplete="off" spellCheck={false} />
              </label>
              <label htmlFor={`${ids}-kind`} className="flex flex-col gap-1 text-xs text-muted-foreground">
                {t("kind")}
                <NativeSelect id={`${ids}-kind`} name="kind" defaultValue={params.kind ?? ""}>
                  <NativeSelectOption value="">{t("all")}</NativeSelectOption>
                  {CREDENTIAL_KINDS.map((kind) => (
                    <NativeSelectOption key={kind} value={kind}>
                      {t(`kinds.${kind}`)}
                    </NativeSelectOption>
                  ))}
                </NativeSelect>
              </label>
              <label htmlFor={`${ids}-state`} className="flex flex-col gap-1 text-xs text-muted-foreground">
                {t("state")}
                <NativeSelect id={`${ids}-state`} name="state" defaultValue={params.state ?? ""}>
                  <NativeSelectOption value="">{t("all")}</NativeSelectOption>
                  {CREDENTIAL_STATES.map((value) => (
                    <NativeSelectOption key={value} value={value}>
                      {t(`states.${value}`)}
                    </NativeSelectOption>
                  ))}
                </NativeSelect>
              </label>
              <Button type="submit">{t("apply")}</Button>
              {hasFilters ? (
                <Button type="button" variant="outline" onClick={clear}>
                  {t("clear")}
                </Button>
              ) : null}
              {state.status === "success" ? <span className="ml-auto text-xs text-muted-foreground">{t("count", { count: state.data.length })}</span> : null}
            </form>
          }
        >
          <QueryView state={state} loading={<TableSkeleton rows={6} />}>
            {(data) =>
              data.length === 0 ? (
                hasFilters ? (
                  <NoResults title={t("noMatchTitle")} filters={[]} onClear={clear} />
                ) : (
                  <EmptyState icon={LockKeyhole} title={t("emptyTitle")} />
                )
              ) : (
                <CredentialsTable credentials={data} caption={t("caption")} />
              )
            }
          </QueryView>
        </DataCard>
      </section>
    </>
  );
}
