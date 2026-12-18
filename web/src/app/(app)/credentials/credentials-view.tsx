"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { AccountsPage } from "@/components/accounts/accounts-page";
import { notify } from "@/components/feedback/toast";
import { secretsQuery } from "@/components/secrets/queries";
import { SecretDialog } from "@/components/secrets/secret-dialog";
import { SecretsPage } from "@/components/secrets/secrets-page";
import { browserApi } from "@/lib/api/browser";
import type { ApiErrorInfo } from "@/lib/api/errors";

export function CredentialsView({ initialError }: { initialError: ApiErrorInfo | null }) {
  const [adding, setAdding] = useState(false);
  const secrets = useQuery({ ...secretsQuery(browserApi), enabled: adding });
  return (
    <>
      <AccountsPage initialError={initialError} secretsPanel={(panel) => <SecretsPage initialError={null} embedded {...panel} />} onAddSecret={() => setAdding(true)} />
      <SecretDialog open={adding} onOpenChange={setAdding} secret={null} taken={(secrets.data ?? []).map((secret) => secret.name)} onSaved={notify} />
    </>
  );
}
