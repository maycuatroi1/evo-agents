"use client";

import { type RefObject, useEffect, useSyncExternalStore } from "react";

import { characterKeyBlocked, useCharacterKeys } from "@/lib/keyboard";

export { takesText } from "@/lib/keyboard";

const fields = new Set<RefObject<HTMLInputElement | null>>();

const listeners = new Set<() => void>();

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

function changed() {
  for (const listener of listeners) listener();
}

function usable(input: HTMLInputElement): boolean {
  if (!input.isConnected || input.disabled || input.readOnly) return false;
  // A modal hides the rest of the page from assistive technology (aria-hidden or inert); a field there is out of reach.
  if (input.closest('[aria-hidden="true"], [inert]')) return false;
  return input.getClientRects().length > 0;
}

export function shortcutTarget(): HTMLInputElement | null {
  const inputs = [...fields]
    .map((ref) => ref.current)
    .filter((input): input is HTMLInputElement => input !== null && usable(input));
  inputs.sort((a, b) => (a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1));
  return inputs[0] ?? null;
}

function onKeyDown(event: KeyboardEvent) {
  if (event.key !== "/" || characterKeyBlocked(event)) return;
  const input = shortcutTarget();
  if (!input) return;
  event.preventDefault(); // the slash is not typed into the field
  input.focus();
  input.select();
}

export function useSearchShortcut(ref: RefObject<HTMLInputElement | null>, enabled = true): boolean {
  const registered = useSyncExternalStore(subscribe, () => fields.has(ref), () => false);
  const characterKeys = useCharacterKeys();
  useEffect(() => {
    if (!enabled) return;
    fields.add(ref);
    if (fields.size === 1) document.addEventListener("keydown", onKeyDown);
    changed();
    return () => {
      fields.delete(ref);
      if (fields.size === 0) document.removeEventListener("keydown", onKeyDown);
      changed();
    };
  }, [ref, enabled]);
  return enabled && registered && characterKeys;
}
