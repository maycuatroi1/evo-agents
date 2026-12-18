"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { AccountsPage, type AddStart } from "@/components/accounts/accounts-page";
import { notify } from "@/components/feedback/toast";
import { AddCredentialDialog } from "@/components/secrets/add-credential-dialog";
import { secretsQuery } from "@/components/secrets/queries";
import { SecretDialog } from "@/components/secrets/secret-dialog";
import { SecretsPage } from "@/components/secrets/secrets-page";
import { browserApi } from "@/lib/api/browser";
import type { ApiErrorInfo } from "@/lib/api/errors";

export function CredentialsView({ initialError }: { initialError: ApiErrorInfo | null }) {
  const [start, setStart] = useState<AddStart | null>(null);
  const [flow, setFlow] = useState(false);
  const [adding, setAdding] = useState(false);
  const secrets = useQuery({ ...secretsQuery(browserApi), enabled: adding || flow });
  const taken = (secrets.data ?? []).map((secret) => secret.name);
  return (
    <>
      <AccountsPage
        initialError={initialError}
        secretsPanel={(panel) => <SecretsPage initialError={null} embedded {...panel} />}
        onAdd={(next) => {
          setStart(next);
          setFlow(true);
        }}
      />
      <AddCredentialDialog
        open={flow}
        onOpenChange={setFlow}
        taken={taken}
        onClaude={() => start?.claude()}
        onProviderKey={() => start?.providerKey()}
        onOther={() => {
          start?.secrets();
          setAdding(true);
        }}
        onSaved={notify}
      />
      <SecretDialog open={adding} onOpenChange={setAdding} secret={null} taken={taken} onSaved={notify} />
    </>
  );
}
