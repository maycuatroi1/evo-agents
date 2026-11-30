"use client";

import { createContext, type ReactNode, use, useCallback, useMemo, useRef, useState } from "react";

type Insert = (text: string) => void;
type Inserter = { register: (insert: Insert | null) => void; insert: Insert | null };

/** The run composer mounted under the provider registers here (run-composer.tsx); a part of the page inserts through it. */
export const InsertContext = createContext<Inserter | null>(null);

/**
 * Lets a part of the page put text into the run composer under it: on the diff page, a click on a line number puts
 * "File: path, Line: N" into the message. Without a composer mounted, `useComposerInsert` gives null and nothing
 * offers it.
 */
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

/** Put text into the page's composer, or null while none takes it. */
export function useComposerInsert(): Insert | null {
  return use(InsertContext)?.insert ?? null;
}

/** The line a click on a diff's line number puts into the composer. */
export function lineReference(path: string, line: number): string {
  return `File: ${path}, Line: ${line}`;
}
