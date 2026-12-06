"use client";

import { createContext, useContext } from "react";

export const HomeTaskContext = createContext<((chatId: number) => void) | null>(null);

export function useHomeTask(): ((chatId: number) => void) | null {
  return useContext(HomeTaskContext);
}
