"use client";

import { useEffect, useSyncExternalStore } from "react";

type Named = { path: string; label: string };

let current: Named | null = null;
const listeners = new Set<() => void>();

function emit(): void {
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function usePageCrumb(path: string, label: string | null): void {
  useEffect(() => {
    if (!label) return;
    current = { path, label };
    emit();
    return () => {
      if (current?.path === path && current.label === label) {
        current = null;
        emit();
      }
    };
  }, [path, label]);
}

export function usePageCrumbLabel(path: string): string | null {
  const named = useSyncExternalStore(
    subscribe,
    () => current,
    () => null,
  );
  return named && named.path === path ? named.label : null;
}
