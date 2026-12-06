import * as React from "react";

const MOBILE_BREAKPOINT = 768;
const QUERY = `(max-width: ${MOBILE_BREAKPOINT - 1}px)`;

function canMatch(): boolean {
  return typeof window !== "undefined" && typeof window.matchMedia === "function";
}

function subscribe(onChange: () => void): () => void {
  if (!canMatch()) return () => {};
  const mql = window.matchMedia(QUERY);
  mql.addEventListener("change", onChange);
  return () => mql.removeEventListener("change", onChange);
}

function snapshot(): boolean {
  return canMatch() && window.matchMedia(QUERY).matches;
}

const MobileHint = React.createContext(false);

export function MobileHintProvider({ mobile, children }: { mobile: boolean; children: React.ReactNode }) {
  return React.createElement(MobileHint.Provider, { value: mobile }, children);
}

export function useIsMobile(): boolean {
  const hint = React.useContext(MobileHint);
  return React.useSyncExternalStore(subscribe, snapshot, () => hint);
}
