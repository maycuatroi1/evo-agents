"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { usePathname } from "next/navigation";
import { useEffect, useSyncExternalStore } from "react";

import { browserApi } from "@/lib/api/browser";
import {
  INBOX_SEEN_KEY,
  readInboxSeen,
  readShowCount,
  setAppBadge,
  setFaviconDot,
  TAB_COUNT_EVENT,
  titleWithCount,
  writeInboxSeen,
} from "@/lib/attention-badge";
import { attentionQuery, notificationKeys } from "@/lib/notification-queries";

export const HIDDEN_REFRESH_MS = 60_000;
const VISIBLE_REFRESH_MS = 10_000;

function subscribeSwitch(notify: () => void) {
  window.addEventListener(TAB_COUNT_EVENT, notify);
  window.addEventListener("storage", notify);
  return () => {
    window.removeEventListener(TAB_COUNT_EVENT, notify);
    window.removeEventListener("storage", notify);
  };
}

export function useShowCount(): boolean {
  return useSyncExternalStore(subscribeSwitch, () => readShowCount(), () => true);
}

export function useAttentionBadge(): void {
  const pathname = usePathname();
  const enabled = useShowCount();
  const queryClient = useQueryClient();
  const { data, dataUpdatedAt } = useQuery({
    ...attentionQuery(browserApi, readInboxSeen),
    refetchInterval: () => (typeof document !== "undefined" && document.hidden ? HIDDEN_REFRESH_MS : VISIBLE_REFRESH_MS), // no document while the server renders
    refetchIntervalInBackground: true,
  });
  const count = enabled ? (data?.count ?? 0) : 0;

  // The Inbox is open: what came before this moment is seen, and the count is asked again without it.
  const inbox = pathname === "/inbox";
  useEffect(() => {
    if (inbox) void queryClient.invalidateQueries({ queryKey: notificationKeys.attention });
  }, [inbox, queryClient]);
  // And while it stays open, whatever the hub answered is seen too.
  useEffect(() => {
    if (inbox) writeInboxSeen();
  }, [inbox, dataUpdatedAt]);

  // A push of a decision, through the service worker: read again at once.
  useEffect(() => {
    const worker = navigator.serviceWorker;
    if (!worker) return;
    const onMessage = (event: MessageEvent) => {
      if (event.data?.type === "attention") void queryClient.invalidateQueries({ queryKey: notificationKeys.attention });
    };
    worker.addEventListener("message", onMessage);
    return () => worker.removeEventListener("message", onMessage);
  }, [queryClient]);

  // Only a changed number touches the tab. A page that sets its own title drops the prefix; the observer puts it back.
  useEffect(() => {
    const apply = () => {
      const next = titleWithCount(document.title, count);
      if (next !== document.title) document.title = next;
    };
    apply();
    const title = document.querySelector("title");
    if (!title) return;
    const observer = new MutationObserver(apply);
    observer.observe(title, { childList: true, characterData: true, subtree: true });
    return () => observer.disconnect();
  }, [count]);

  useEffect(() => {
    void setFaviconDot(count > 0);
    void setAppBadge(count);
  }, [count]);

  // The "seen" of another tab of this browser counts here too.
  useEffect(() => {
    const onStorage = (event: StorageEvent) => {
      if (event.key === INBOX_SEEN_KEY) void queryClient.invalidateQueries({ queryKey: notificationKeys.attention });
    };
    window.addEventListener("storage", onStorage);
    return () => window.removeEventListener("storage", onStorage);
  }, [queryClient]);
}
