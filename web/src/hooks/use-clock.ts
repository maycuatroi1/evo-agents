import { useCallback, useSyncExternalStore } from "react";

/**
 * The browser's clock, read again only at the times `due` names: `due(now)` is when what the caller shows changes next
 * (null for never), so a page with many such cells sets one timer per cell for that moment instead of ticking every
 * second (use-now.ts). Null on the server and during hydration, so the two renders agree. Memoize `due`.
 */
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
