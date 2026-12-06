import { useSyncExternalStore } from "react";

export type ModifierKey = "meta" | "ctrl";

const APPLE = /Mac|iPhone|iPad|iPod/i;

function platform(): string {
  const data = (navigator as Navigator & { userAgentData?: { platform?: string } }).userAgentData;
  return data?.platform || navigator.platform || navigator.userAgent;
}

const subscribe = () => () => {};
const client = (): ModifierKey => (APPLE.test(platform()) ? "meta" : "ctrl");
const server = (): ModifierKey | null => null;

export function useModifierKey(): ModifierKey | null {
  return useSyncExternalStore(subscribe, client, server);
}

export function isSendShortcut(event: Pick<KeyboardEvent, "key" | "metaKey" | "ctrlKey" | "altKey" | "shiftKey" | "isComposing">): boolean {
  return event.key === "Enter" && (event.metaKey || event.ctrlKey) && !event.altKey && !event.shiftKey && !event.isComposing;
}

const IME_KEY_CODE = 229;

export function isChatSend(event: Pick<KeyboardEvent, "key" | "metaKey" | "ctrlKey" | "altKey" | "shiftKey" | "isComposing" | "keyCode">, touch: boolean): boolean {
  if (event.isComposing || event.keyCode === IME_KEY_CODE) return false;
  if (isSendShortcut(event)) return true;
  return !touch && event.key === "Enter" && !event.shiftKey && !event.altKey && !event.metaKey && !event.ctrlKey;
}

export type KeyPart = "mod" | "shift" | "enter" | "esc" | (string & {});

export function keyText(part: KeyPart, modifier: ModifierKey | null): string {
  if (part === "mod") return modifier === "meta" ? "⌘" : "Ctrl";
  if (part === "shift") return modifier === "meta" ? "⇧" : "Shift";
  if (part === "enter") return "↵";
  if (part === "esc") return "Esc";
  return part.toUpperCase();
}

export function comboText(parts: readonly KeyPart[], modifier: ModifierKey | null): string {
  const texts = parts.map((part) => keyText(part, modifier));
  return modifier === "meta" ? texts.join("") : texts.join(" ");
}

const NOT_TEXT = new Set(["button", "checkbox", "color", "file", "hidden", "image", "radio", "range", "reset", "submit"]);

const EDITABLE = '[contenteditable=""], [contenteditable="true"], [contenteditable="plaintext-only"]';

export function takesText(target: EventTarget | Element | null): boolean {
  if (!(target instanceof Element)) return false;
  if (target instanceof HTMLInputElement) return !NOT_TEXT.has(target.type);
  if (target instanceof HTMLTextAreaElement || target instanceof HTMLSelectElement) return true;
  // isContentEditable, or the attribute itself where an engine does not compute it (jsdom).
  if (target instanceof HTMLElement && (target.isContentEditable || target.closest(EDITABLE) !== null)) return true;
  const role = target.getAttribute("role");
  return role === "textbox" || role === "combobox" || role === "searchbox";
}

const OWNS_KEYS = [
  ".hub-terminal",
  '[role="dialog"]',
  '[role="alertdialog"]',
  '[role="menu"]',
  '[role="menubar"]',
  '[role="listbox"]',
  '[role="tree"]',
  '[role="grid"]',
  '[role="application"]',
].join(", ");

const OPEN_OVERLAY = '[role="dialog"][data-state="open"], [role="alertdialog"][data-state="open"]';

function ownsKeys(target: EventTarget | Element | null): boolean {
  if (takesText(target)) return true;
  return target instanceof Element && target.closest(OWNS_KEYS) !== null;
}

const CHARACTER_KEYS = "hub.shortcuts.characterKeys";

const listeners = new Set<() => void>();

let memory: boolean | null = null;

function readCharacterKeys(): boolean {
  if (memory !== null) return memory;
  try {
    return window.localStorage.getItem(CHARACTER_KEYS) !== "off";
  } catch {
    return true; // storage refused (a private window, blocked site data): the keys stay on
  }
}

function subscribeCharacterKeys(listener: () => void) {
  listeners.add(listener);
  const onStorage = (event: StorageEvent) => {
    if (event.key === CHARACTER_KEYS || event.key === null) listener();
  };
  window.addEventListener("storage", onStorage); // another tab changed it
  return () => {
    listeners.delete(listener);
    window.removeEventListener("storage", onStorage);
  };
}

export function characterKeysOn(): boolean {
  return typeof window === "undefined" ? true : readCharacterKeys();
}

export function setCharacterKeys(on: boolean): void {
  try {
    if (on) window.localStorage.removeItem(CHARACTER_KEYS);
    else window.localStorage.setItem(CHARACTER_KEYS, "off");
  } catch {
    memory = on; // storage refused: the choice lasts until the page reloads
  }
  for (const listener of listeners) listener();
}

export function useCharacterKeys(): boolean {
  return useSyncExternalStore(subscribeCharacterKeys, readCharacterKeys, () => true);
}

export function characterKeyBlocked(
  event: Pick<KeyboardEvent, "defaultPrevented" | "isComposing" | "repeat" | "ctrlKey" | "metaKey" | "altKey" | "target">,
): boolean {
  if (event.defaultPrevented || event.isComposing || event.repeat) return true;
  if (event.ctrlKey || event.metaKey || event.altKey) return true;
  if (!characterKeysOn()) return true;
  if (ownsKeys(event.target) || ownsKeys(document.activeElement)) return true;
  return document.querySelector(OPEN_OVERLAY) !== null;
}
