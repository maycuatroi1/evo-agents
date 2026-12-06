"use client";

import { createContext, type ReactNode, use, useCallback, useMemo, useRef, useState } from "react";

type Insert = (text: string) => void;
type Inserter = { register: (insert: Insert | null) => void; insert: Insert | null };

export const InsertContext = createContext<Inserter | null>(null);

export function ComposerInsertProvider({ children }: { children: ReactNode }) {
  const target = useRef<Insert | null>(null);
  const [ready, setReady] = useState(false);
  const register = useCallback((insert: Insert | null) => {
    target.current = insert;
    setReady(insert !== null);
  }, []);
  const value = useMemo<Inserter>(() => ({ register, insert: ready ? (text) => target.current?.(text) : null }), [ready, register]);
  return <InsertContext value={value}>{children}</InsertContext>;
}

export function useComposerInsert(): Insert | null {
  return use(InsertContext)?.insert ?? null;
}

export function lineReference(path: string, line: number): string {
  return `File: ${path}, Line: ${line}`;
}
