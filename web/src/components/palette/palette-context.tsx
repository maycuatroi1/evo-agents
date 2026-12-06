"use client";

import dynamic from "next/dynamic";
import { createContext, type ReactNode, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";

import { takesText, useModifierKey } from "@/lib/keyboard";

const loadPalette = () => import("./command-palette");
const LazyCommandPalette = dynamic(() => loadPalette().then((module) => module.CommandPalette), { ssr: false });

export const preloadPalette = () => void loadPalette();

type PaletteState = { open: boolean; openPalette: (from?: HTMLElement | null) => void };

const PaletteContext = createContext<PaletteState | null>(null);

const OPEN_OVERLAY = '[role="dialog"][data-state="open"], [role="alertdialog"][data-state="open"]';

export function isPaletteShortcut(
  event: Pick<KeyboardEvent, "key" | "code" | "metaKey" | "ctrlKey" | "altKey" | "shiftKey" | "isComposing" | "target">,
  apple: boolean,
): boolean {
  if (event.altKey || event.shiftKey || event.isComposing) return false;
  if ((event.key ?? "").toLowerCase() !== "k" && event.code !== "KeyK") return false;
  if (event.metaKey === event.ctrlKey) return false;
  if (event.target instanceof Element && event.target.closest(".hub-terminal")) return false;
  return !(apple && event.ctrlKey && takesText(event.target));
}

export function CommandPaletteProvider({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const [mounted, setMounted] = useState(false);
  const opener = useRef<HTMLElement | null>(null);
  const isOpen = useRef(false);
  const apple = useModifierKey() === "meta";

  const openPalette = useCallback((from?: HTMLElement | null) => {
    const active = document.activeElement;
    opener.current = from ?? (active instanceof HTMLElement && active !== document.body ? active : null);
    isOpen.current = true;
    setMounted(true);
    setOpen(true);
  }, []);

  const changeOpen = useCallback((next: boolean) => {
    isOpen.current = next;
    setOpen(next);
  }, []);

  const restoreFocus = useCallback(() => {
    const target = opener.current;
    opener.current = null;
    if (target?.isConnected) target.focus();
  }, []);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || !isPaletteShortcut(event, apple)) return;
      if (isOpen.current) {
        event.preventDefault();
        changeOpen(false);
        return;
      }
      if (document.querySelector(OPEN_OVERLAY)) return;
      event.preventDefault(); // the browser's own Ctrl K (its search bar) does not open as well
      openPalette();
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [apple, changeOpen, openPalette]);

  const value = useMemo(() => ({ open, openPalette }), [open, openPalette]);
  return (
    <PaletteContext.Provider value={value}>
      {children}
      {mounted ? <LazyCommandPalette open={open} onOpenChange={changeOpen} restoreFocus={restoreFocus} /> : null}
    </PaletteContext.Provider>
  );
}

export function usePalette(): PaletteState {
  const state = useContext(PaletteContext);
  if (!state) throw new Error("usePalette needs CommandPaletteProvider");
  return state;
}
