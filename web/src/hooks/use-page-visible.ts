import { useSyncExternalStore } from "react";

/**
 * Whether the page is in view (`document.visibilityState`): a clock that only a reader can see stops in a tab in the
 * background and catches up when it comes back. True on the server and during hydration.
 */
function subscribe(listener: () => void): () => void {
  document.addEventListener("visibilitychange", listener);
  return () => document.removeEventListener("visibilitychange", listener);
}

const visible = () => document.visibilityState !== "hidden";
const always = () => true;

export function usePageVisible(): boolean {
  return useSyncExternalStore(subscribe, visible, always);
}
