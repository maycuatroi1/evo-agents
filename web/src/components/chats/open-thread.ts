"use client";

import { createContext, useContext } from "react";

export const OpenThreadContext = createContext<((root: number) => void) | null>(null);

export function useOpenThread(): ((root: number) => void) | null {
  return useContext(OpenThreadContext);
}
