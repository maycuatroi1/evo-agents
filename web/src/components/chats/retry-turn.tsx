"use client";

import { useMutation } from "@tanstack/react-query";
import { RotateCcw } from "lucide-react";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/button";
import { browserApi } from "@/lib/api/browser";
import { toInfo } from "@/lib/api/errors";
import { retryChatTurn } from "@/lib/chat-queries";

/**
 * Retry turn on the line of a turn that failed or was lost: the hub runs the agent again on exactly the message that
 * woke it, for the person who wrote that message alone. The new turn's line follows in the thread; a refusal (someone
 * else's turn, a later turn already ran) shows next to the button.
 */
export function RetryTurn({ chatId, runId }: { chatId: number; runId: number }) {
  const t = useTranslations("chats.message.turn");
  const retry = useMutation({ mutationFn: () => retryChatTurn(browserApi(), chatId, runId) });
  const refused = retry.error ? toInfo(retry.error).message : null;
  return (
    <>
      <Button
        type="button"
        variant="ghost"
        size="sm"
        className="h-6 shrink-0 gap-1 px-1.5 text-xs text-muted-foreground"
        busy={retry.isPending}
        disabled={retry.isSuccess}
        aria-label={t("retryLabel", { id: runId })}
        onClick={() => retry.mutate()}
        data-testid="turn-retry"
      >
        <RotateCcw aria-hidden="true" />
        {retry.isSuccess ? t("retried") : t("retry")}
      </Button>
      <span aria-live="polite" className="text-xs text-danger empty:hidden" data-testid="turn-retry-error">
        {refused}
      </span>
    </>
  );
}
