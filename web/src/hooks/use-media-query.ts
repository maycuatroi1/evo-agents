import * as React from "react";

function canMatch(): boolean {
  return typeof window !== "undefined" && typeof window.matchMedia === "function";
}

export function useMediaQuery(query: string, serverValue = false): boolean {
  const subscribe = React.useCallback(
    (onChange: () => void) => {
      if (!canMatch()) return () => {};
      const mql = window.matchMedia(query);
      mql.addEventListener("change", onChange);
      return () => mql.removeEventListener("change", onChange);
    },
    [query],
  );
  const snapshot = React.useCallback(() => canMatch() && window.matchMedia(query).matches, [query]);
  return React.useSyncExternalStore(subscribe, snapshot, () => serverValue);
}

export const XL_QUERY = "(min-width: 80rem)";

export const TOUCH_QUERY = "(hover: none) and (pointer: coarse)";
