"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useCallback } from "react";

import { useWriteFailure, type WriteFailure } from "@/components/feedback/notice";
import { notify, notifyFailure } from "@/components/feedback/toast";
import { browserApi } from "@/lib/api/browser";
import { isApiError } from "@/lib/api/errors";
import { chatKeys, markAllChatsRead } from "@/lib/chat-queries";
import type { ChatSummary } from "@/lib/chats";
import { LOGIN_PATH } from "@/lib/config";
import { whoamiQuery } from "@/lib/queries";

export function useMe(): string | null {
  const { data } = useQuery(whoamiQuery(browserApi));
  return data?.login ?? null;
}

export function useChatFailure() {
  const t = useTranslations("chats.errors");
  const failure = useWriteFailure();
  return useCallback(
    (error: unknown): WriteFailure => {
      if (isApiError(error) && error.kind === "unauthorized") window.location.assign(LOGIN_PATH);
      const base = failure(error, { 403: t("forbidden"), 404: t("notFound"), 409: t("conflict"), 422: t("invalid") });
      const message = isApiError(error) ? error.info.message : null;
      const refused = [403, 404, 409, 422].includes(base.status);
      return refused && message ? { ...base, detail: t("hubSays", { message }) } : base;
    },
    [failure, t],
  );
}

export function useReadAllChats() {
  const t = useTranslations("chats.list");
  const client = useQueryClient();
  const failure = useChatFailure();
  return useMutation({
    mutationFn: () => markAllChatsRead(browserApi()),
    onSuccess: (result) => {
      client.setQueryData<ChatSummary[]>(chatKeys.list, (chats) => chats?.map((chat) => ({ ...chat, unread: 0 })));
      void client.invalidateQueries({ queryKey: chatKeys.all });
      notify({ tone: "success", text: t("markedAllRead", { count: result.chats }) });
    },
    onError: (error) => void notifyFailure(t("markAllReadFailed"), failure(error)),
  });
}
