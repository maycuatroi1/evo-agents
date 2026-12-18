"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";
import { useState } from "react";

import { CredentialDetail } from "@/components/accounts/credential-detail";
import { LazyProviderDeleteDialog } from "@/components/accounts/provider-lazy";
import { accountKeys, accountQuery } from "@/components/accounts/queries";
import { ConfirmAction } from "@/components/feedback/confirm-action";
import { useWriteFailure, type WriteFailure } from "@/components/feedback/notice";
import { notify } from "@/components/feedback/toast";
import { deleteSecret, secretsQuery } from "@/components/secrets/queries";
import { SecretSummary } from "@/components/secrets/secret-summary";
import { TableSkeleton } from "@/components/states/states";
import { browserApi } from "@/lib/api/browser";
import { isApiError } from "@/lib/api/errors";

export function CredentialView({ name }: { name: string }) {
  const t = useTranslations("accounts.credential");
  const router = useRouter();
  const queryClient = useQueryClient();
  const failureOf = useWriteFailure();
  const account = useQuery(accountQuery(browserApi, name));
  const missing = account.isError && isApiError(account.error) && account.error.info.status === 404;
  const secrets = useQuery({ ...secretsQuery(browserApi), enabled: missing });
  const [confirming, setConfirming] = useState(false);
  const [error, setError] = useState<WriteFailure | null>(null);
  const remove = useMutation({
    mutationFn: () => deleteSecret(browserApi(), name),
    onSettled: () => Promise.all([queryClient.invalidateQueries({ queryKey: accountKeys.all }), queryClient.invalidateQueries({ queryKey: ["secrets"] })]),
  });
  const confirm = async () => {
    setError(null);
    try {
      await remove.mutateAsync();
    } catch (caught) {
      setError(failureOf(caught));
      return;
    }
    notify({ tone: "success", text: t("deleted", { name }) });
    router.push("/credentials");
  };
  const gateway = account.data?.gateway ?? false;
  const secret = secrets.data?.find((item) => item.name === name);
  return (
    <>
      {account.data ? (
        <CredentialDetail account={account.data} onDelete={() => setConfirming(true)} />
      ) : missing && secret ? (
        <SecretSummary secret={secret} onDelete={() => setConfirming(true)} />
      ) : missing && !secrets.isPending ? (
        <p className="text-sm text-muted-foreground" role="alert" data-testid="credential-missing">
          {t("missing", { name })}
        </p>
      ) : account.isError && !missing ? (
        <p className="text-sm text-danger" role="alert">
          {t("loadFailed")}
        </p>
      ) : (
        <TableSkeleton rows={4} />
      )}
      {gateway && account.data ? (
        <LazyProviderDeleteDialog account={account.data} open={confirming} onOpenChange={setConfirming} />
      ) : (
        <ConfirmAction
          open={confirming}
          onOpenChange={setConfirming}
          title={t("deleteTitle", { name })}
          description={<p>{t("deleteText")}</p>}
          confirmLabel={t("delete")}
          pendingLabel={t("deleting")}
          cancelLabel={t("cancel")}
          pending={remove.isPending}
          error={error}
          onConfirm={() => void confirm()}
          testId="credential-delete-dialog"
        />
      )}
    </>
  );
}
