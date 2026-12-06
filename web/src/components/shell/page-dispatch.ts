let entries: readonly { id: string; open: () => void }[] = [];
const listeners = new Set<() => void>();

function changed() {
  for (const listener of listeners) listener();
}

export function pageDispatch(): (() => void) | undefined {
  return entries.at(-1)?.open;
}

export function registerPageDispatch(id: string, open: () => void): () => void {
  entries = [...entries, { id, open }];
  changed();
  return () => {
    entries = entries.filter((entry) => entry.id !== id);
    changed();
  };
}

export function isPageDispatchRegistered(id: string): boolean {
  return entries.some((entry) => entry.id === id);
}

export function subscribePageDispatch(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}
