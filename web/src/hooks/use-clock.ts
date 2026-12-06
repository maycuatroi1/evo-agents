import { useCallback, useSyncExternalStore } from "react";

let stamp = 0;
const read = () => stamp || (stamp = Date.now());
const none = () => null;

export function useClock(due: (now: number) => number | null): number | null {
  const subscribe = useCallback(
    (notify: () => void) => {
      let timer: ReturnType<typeof setTimeout> | undefined;
      const arm = () => {
        const now = Date.now();
        stamp = now; // React reads the clock again once subscribed, so a cell mounted late starts from now
        const at = due(now);
        if (at !== null) {
          timer = setTimeout(() => {
            arm();
            notify();
          }, Math.max(0, at - now) + 50);
        }
      };
      arm();
      return () => clearTimeout(timer);
    },
    [due],
  );
  return useSyncExternalStore(subscribe, read, none);
}
