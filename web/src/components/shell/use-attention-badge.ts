"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useSyncExternalStore } from "react";

import { readShowCount, setAppBadge, setFaviconDot, TAB_COUNT_EVENT, titleWithCount } from "@/lib/attention-badge";

import { refreshNeedsYou, useNeedsYouBadge } from "./nav-counts";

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
  const enabled = useShowCount();
  const queryClient = useQueryClient();
  const needsYou = useNeedsYouBadge(() => (typeof document !== "undefined" && document.hidden ? HIDDEN_REFRESH_MS : VISIBLE_REFRESH_MS)); // no document while the server renders
  const count = enabled ? (needsYou ?? 0) : 0;

  useEffect(() => {
    const worker = navigator.serviceWorker;
    if (!worker) return;
    const onMessage = (event: MessageEvent) => {
      if (event.data?.type === "attention") void refreshNeedsYou(queryClient);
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
}
