import { useSyncExternalStore } from "react";

function subscribe(listener: () => void): () => void {
  document.addEventListener("visibilitychange", listener);
  return () => document.removeEventListener("visibilitychange", listener);
}

const visible = () => document.visibilityState !== "hidden";
const always = () => true;

export function usePageVisible(): boolean {
  return useSyncExternalStore(subscribe, visible, always);
}
