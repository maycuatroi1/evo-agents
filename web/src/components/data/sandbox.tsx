"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { FlaskConical } from "lucide-react";
import { useTranslations } from "next-intl";

import { notify } from "@/components/feedback/toast";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { isApiError } from "@/lib/api/errors";
import { LOGIN_PATH } from "@/lib/config";

export type Sandboxed = { sandboxed_at?: string | null; sandboxed_by?: string | null };

export function isSandboxed(item: Sandboxed | null | undefined): boolean {
  return Boolean(item?.sandboxed_at);
}

export function SandboxBadge({ item, className }: { item: Sandboxed; className?: string }) {
  const t = useTranslations("sandbox");
  if (!isSandboxed(item)) return null;
  return (
    <Badge variant="warning" className={className} data-testid="sandbox-badge">
      <FlaskConical aria-hidden="true" />
      {t("badge")}
      {item.sandboxed_by ? <span className="sr-only">{t("flaggedBy", { login: item.sandboxed_by })}</span> : null}
    </Badge>
  );
}

function failed(error: unknown): string | null {
  if (isApiError(error) && error.kind === "unauthorized") {
    window.location.assign(LOGIN_PATH);
    return null;
  }
  return isApiError(error) ? error.info.message : null;
}

export function useSandboxFlag(put: (sandboxed: boolean) => Promise<unknown>) {
  const t = useTranslations("sandbox");
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: put,
    onSuccess: (_, sandboxed) => {
      notify({ tone: "success", text: sandboxed ? t("flagged") : t("cleared") });
      void queryClient.invalidateQueries();
    },
    onError: (error) => {
      const detail = failed(error);
      if (detail !== null || !isApiError(error)) notify({ tone: "error", text: t("failed"), detail });
    },
  });
}

export function SandboxButton({
  item,
  put,
  className,
}: {
  item: Sandboxed;
  put: (sandboxed: boolean) => Promise<unknown>;
  className?: string;
}) {
  const t = useTranslations("sandbox");
  const flag = useSandboxFlag(put);
  const flagged = isSandboxed(item);
  return (
    <Button
      variant="outline"
      size="sm"
      className={className}
      aria-busy={flag.isPending || undefined}
      disabled={flag.isPending}
      onClick={() => flag.mutate(!flagged)}
      data-testid="sandbox-toggle"
    >
      <FlaskConical aria-hidden="true" />
      {flagged ? t("unmark") : t("mark")}
    </Button>
  );
}
