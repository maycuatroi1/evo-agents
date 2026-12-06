"use client";

import { Search, X } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";

import { Kbd } from "@/components/ui/kbd";
import { cn } from "@/lib/utils";

import { useSearchShortcut } from "./search-shortcut";

type SearchFieldProps = {
  value: string;
  onCommit: (value: string) => void;
  label: string;
  placeholder: string;
  clearLabel: string;
  debounce?: number;
  maxLength?: number;
  shortcut?: boolean;
  controls?: string;
  className?: string;
  testId?: string;
};

export function SearchField({
  value,
  onCommit,
  label,
  placeholder,
  clearLabel,
  debounce = 300,
  maxLength = 500,
  shortcut = true,
  controls,
  className,
  testId,
}: SearchFieldProps) {
  const id = useId();
  const input = useRef<HTMLInputElement>(null);
  const [draft, setDraft] = useState(value);
  const [committed, setCommitted] = useState(value);
  // The query typed and not committed yet: the timer of its pause, and the page (its path) it was typed on.
  const pending = useRef<{ timer: ReturnType<typeof setTimeout>; page: string } | null>(null);
  const slash = useSearchShortcut(input, shortcut);

  // The URL changed without this field (back, a link, "clear filters"): show what it says now.
  if (value !== committed) {
    setCommitted(value);
    setDraft(value);
  }

  useEffect(() => () => {
    if (pending.current) clearTimeout(pending.current.timer);
  }, []);

  const commit = (next: string) => {
    if (pending.current) clearTimeout(pending.current.timer);
    pending.current = null;
    const trimmed = next.trim();
    setCommitted(trimmed);
    if (trimmed !== value) onCommit(trimmed);
  };

  const settle = (next: string) => {
    const typed = pending.current;
    if (!typed) return;
    if (typed.page === window.location.pathname) {
      commit(next);
    } else {
      clearTimeout(typed.timer);
      pending.current = null;
    }
  };

  const change = (next: string) => {
    setDraft(next);
    if (pending.current) clearTimeout(pending.current.timer);
    const page = window.location.pathname;
    pending.current = { page, timer: setTimeout(() => settle(next), debounce) };
  };

  return (
    <form
      className={cn(
        "flex h-8 w-full min-w-0 items-center gap-2 rounded-sm border border-input bg-card pr-1.5 pl-2.5 text-fg-subtle transition-colors max-md:h-11",
        "focus-within:border-ring focus-within:ring-1 focus-within:ring-ring",
        className,
      )}
      onSubmit={(event) => {
        event.preventDefault();
        commit(draft);
      }}
    >
      <label htmlFor={id} className="sr-only">
        {label}
      </label>
      <Search className="size-4 shrink-0" aria-hidden="true" />
      <input
        ref={input}
        id={id}
        type="search"
        value={draft}
        maxLength={maxLength}
        placeholder={placeholder}
        autoComplete="off"
        spellCheck={false}
        enterKeyHint="search"
        aria-keyshortcuts={slash ? "/" : undefined}
        aria-controls={controls}
        className="h-full min-w-0 flex-1 bg-transparent text-base text-foreground outline-none placeholder:text-fg-subtle focus-visible:outline-none md:text-[13px] [&::-webkit-search-cancel-button]:hidden"
        onChange={(event) => change(event.target.value)}
        onBlur={() => settle(draft)}
        onKeyDown={(event) => {
          if (event.key === "Escape" && draft) {
            event.preventDefault();
            setDraft("");
            commit("");
          }
        }}
        data-testid={testId}
      />
      {draft ? (
        <button
          type="button"
          aria-label={clearLabel}
          title={clearLabel}
          // The field keeps focus, so the query being typed is not committed on the way to clearing it.
          onMouseDown={(event) => event.preventDefault()}
          onClick={() => {
            setDraft("");
            commit("");
            input.current?.focus();
          }}
          className="relative inline-grid size-6 shrink-0 cursor-pointer place-items-center rounded-xs text-fg-subtle transition-colors after:absolute after:-inset-2.5 hover:bg-accent hover:text-foreground md:after:hidden"
        >
          <X className="size-3.5" aria-hidden="true" />
        </button>
      ) : slash ? (
        <Kbd aria-hidden="true" className="mr-0.5 max-md:hidden">
          /
        </Kbd>
      ) : null}
    </form>
  );
}
