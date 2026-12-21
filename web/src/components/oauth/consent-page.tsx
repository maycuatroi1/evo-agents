"use client";

import { Link2Off, ShieldAlert, TriangleAlert, UserCheck } from "lucide-react";
import { useTranslations } from "next-intl";
import { useEffect, useState } from "react";
import { useMutation } from "@tanstack/react-query";

import { HubMark } from "@/components/brand";
import { InlineError } from "@/components/feedback/notice";
import { useHubQuery } from "@/components/states/query-view";
import { ApiErrorState, LoadingState, StatePanel } from "@/components/states/states";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { browserApi } from "@/lib/api/browser";
import { isApiError } from "@/lib/api/errors";
import { loginHref, returnPath } from "@/lib/return-path";
import { CONSENT_PATH } from "@/lib/config";

import { clientDestination, consentViewQuery, decideConsent, type ConsentView } from "./queries";

type Props = { request: string; hubName: string; logoUrl: string | null };

function Facts({ view }: { view: ConsentView }) {
  const t = useTranslations("consent.facts");
  return (
    <dl className="grid grid-cols-1 gap-x-6 gap-y-1 text-sm sm:grid-cols-[auto_minmax(0,1fr)] sm:gap-y-3" data-testid="consent-facts">
      <dt className="text-muted-foreground">{t("client")}</dt>
      <dd className="mb-2 min-w-0 font-mono font-medium break-all sm:mb-0" data-testid="consent-client-host">
        {view.client_host}
      </dd>
      <dt className="text-muted-foreground">{t("calls")}</dt>
      <dd className="mb-2 min-w-0 break-words sm:mb-0" data-testid="consent-client-name">
        {view.client_name}
      </dd>
      <dt className="text-muted-foreground">{t("member")}</dt>
      <dd className="mb-2 min-w-0 font-mono font-medium break-all sm:mb-0" data-testid="consent-login">
        {view.login}
      </dd>
      <dt className="text-muted-foreground">{t("sink")}</dt>
      <dd className="mb-2 min-w-0 font-mono font-medium break-all sm:mb-0" data-testid="consent-sink">
        {view.sink}
      </dd>
      <dt className="text-muted-foreground">{t("returnsTo")}</dt>
      <dd className="min-w-0 font-mono font-medium break-all" data-testid="consent-redirect">
        {view.redirect_host}
      </dd>
    </dl>
  );
}

function Decision({ request, view }: { request: string; view: ConsentView }) {
  const t = useTranslations("consent");
  const [answer, setAnswer] = useState<boolean | null>(null);
  const decide = useMutation({
    mutationFn: (approve: boolean) => {
      setAnswer(approve);
      return decideConsent(browserApi(), request, approve);
    },
    onSuccess: (target) => {
      const destination = clientDestination(target);
      if (destination !== null) window.location.assign(destination);
    },
  });
  const invalid = decide.isError && isApiError(decide.error) && decide.error.status === 400;
  const pending = decide.isPending || decide.isSuccess;

  return (
    <section aria-labelledby="consent-heading" className="flex flex-col gap-6 rounded-md border bg-card p-5 shadow-raised sm:p-8">
      <h1 id="consent-heading" className="text-xl font-semibold tracking-tight text-balance [overflow-wrap:anywhere]">
        {t("heading", { client: view.client_host })}
      </h1>
      <Facts view={view} />
      <Alert data-testid="consent-scope">
        <ShieldAlert aria-hidden="true" />
        <AlertDescription>{t("scope", { login: view.login })}</AlertDescription>
      </Alert>
      {decide.isError ? (
        <InlineError
          text={invalid ? t("expired") : t("failed")}
          requestId={isApiError(decide.error) ? decide.error.info.requestId : null}
        />
      ) : null}
      <div className="flex flex-col-reverse gap-3 border-t pt-6 sm:flex-row sm:justify-end">
        <Button
          type="button"
          variant="outline"
          size="lg"
          className="h-11 sm:w-auto"
          disabled={pending && answer !== false}
          busy={pending && answer === false}
          onClick={() => {
            if (!pending) decide.mutate(false);
          }}
          data-testid="consent-deny"
        >
          {t("deny")}
        </Button>
        <Button
          type="button"
          size="lg"
          className="h-11 sm:w-auto"
          disabled={pending && answer !== true}
          busy={pending && answer === true}
          onClick={() => {
            if (!pending) decide.mutate(true);
          }}
          data-testid="consent-approve"
        >
          <UserCheck aria-hidden="true" />
          {t("approve")}
        </Button>
      </div>
    </section>
  );
}

function ConsentSkeleton() {
  return (
    <LoadingState>
      <div className="flex flex-col gap-4 rounded-md border bg-card p-5 shadow-raised sm:p-8">
        <Skeleton className="h-7 w-3/4 rounded-xs" />
        <Skeleton className="h-4 w-1/2 rounded-xs" />
        <Skeleton className="h-4 w-2/3 rounded-xs" />
        <Skeleton className="mt-4 h-11 w-48 rounded-md" />
      </div>
    </LoadingState>
  );
}

export function ConsentPage({ request, hubName, logoUrl }: Props) {
  const t = useTranslations("consent");
  const state = useHubQuery(consentViewQuery(browserApi, request));
  const unauthorized = state.status === "error" && state.error.status === 401;

  useEffect(() => {
    if (unauthorized) {
      const next = returnPath(`${CONSENT_PATH}?${new URLSearchParams({ request }).toString()}`);
      window.location.assign(loginHref(next));
    }
  }, [unauthorized, request]);

  let body;
  if (state.status === "loading" || unauthorized) body = <ConsentSkeleton />;
  else if (state.status === "error") {
    const status = state.error.status;
    body =
      status === 400 ? (
        <StatePanel icon={Link2Off} title={t("invalidTitle")} description={t("invalidBody")} tone="warning" testId="consent-invalid" />
      ) : status === 403 ? (
        <Alert variant="destructive" data-testid="consent-forbidden">
          <TriangleAlert aria-hidden="true" />
          <AlertDescription>{t("notWeb")}</AlertDescription>
        </Alert>
      ) : (
        <ApiErrorState error={state.error} onRetry={state.retry} />
      );
  } else body = <Decision request={request} view={state.data} />;

  return (
    <main id="main" className="min-h-svh bg-surface-sunken" data-testid="consent-page">
      <div className="mx-auto flex w-full max-w-2xl flex-col gap-8 px-4 py-8 sm:px-6 sm:py-12">
        <header className="flex min-w-0 items-center gap-3">
          <HubMark logoUrl={logoUrl} />
          <span className="truncate text-lg font-semibold tracking-tight">{hubName}</span>
        </header>
        {body}
      </div>
    </main>
  );
}
