"use client";

import { useEffect, useState, type ReactNode } from "react";
import { NARROW_PX } from "@/lib/studio";
import { SegmentedControl } from "./SegmentedControl";
import { Sidebar } from "./Sidebar";

type View = "board" | "list";
const VIEWS = [
  { value: "board", label: "Board" },
  { value: "list", label: "List" },
] as const;

export function AppShell({ login, children }: { login: string; children: ReactNode }) {
  const [open, setOpen] = useState(true);
  const [view, setView] = useState<View>("board");

  useEffect(() => {
    setOpen(window.innerWidth >= NARROW_PX);
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "b") {
        e.preventDefault();
        setOpen((o) => !o);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  return (
    <div className="flex h-screen">
      <Sidebar open={open} />
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex items-center gap-3 border-b border-line bg-surface/70 px-4 py-2 backdrop-blur">
          <button
            type="button"
            onClick={() => setOpen((o) => !o)}
            aria-pressed={open}
            aria-keyshortcuts="Meta+B Control+B"
            className="rounded-lg px-2 py-1 text-sm text-muted hover:bg-accent-soft"
          >
            Sidebar
          </button>
          <SegmentedControl label="View" value={view} options={VIEWS} onChange={setView} />
          <span className="ml-auto text-sm text-muted">{login}</span>
        </header>
        <main className="min-h-0 flex-1 overflow-y-auto p-6">{children}</main>
      </div>
    </div>
  );
}
