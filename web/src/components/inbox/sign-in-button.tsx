"use client";

import { useMutation } from "@tanstack/react-query";
import { LogIn } from "lucide-react";
import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";

import { notify } from "@/components/feedback/toast";
import { projectHref } from "@/components/shell/nav";
import { Button } from "@/components/ui/button";
import { browserApi } from "@/lib/api/browser";
import { call } from "@/lib/api/client";
import { csrfHeaders } from "@/lib/api/csrf";
import { isApiError } from "@/lib/api/errors";

import type { Decision } from "./queries";

export function isLoginDecision(decision: Pick<Decision, "category" | "state">) {
  return decision.category === "login" && decision.state === "open";
}

export function SignInButton({ decision, className }: { decision: Decision; className?: string }) {
  const t = useTranslations("inbox.answer");
  const router = useRouter();
  const signIn = useMutation({
    mutationFn: async () => {
      const api = browserApi();
      return call(
        api.POST("/v1/projects/{project}/decisions/{decision_id}/browser-login", {
          params: { path: { project: decision.project, decision_id: decision.id } },
          headers: await csrfHeaders(api),
        }),
      );
    },
    onSuccess: (run) => {
      router.push(projectHref(decision.project, `runs/${run.id}`));
    },
    onError: (error) =>
      notify({
        tone: "error",
        text: t("signInFailed", { run: decision.run_id }),
        detail: isApiError(error) ? error.info.message : null,
        requestId: isApiError(error) ? error.info.requestId : null,
      }),
  });
  return (
    <Button
      type="button"
      variant="outline"
      onClick={() => signIn.mutate()}
      busy={signIn.isPending}
      disabled={signIn.isSuccess}
      className={className}
      data-testid="decision-signin"
    >
      <LogIn aria-hidden="true" />
      {signIn.isPending || signIn.isSuccess ? t("signInOpening") : t("signIn")}
    </Button>
  );
}
