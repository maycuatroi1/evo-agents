"use client";

import { useId, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { AGENTS } from "@/lib/design/agents";
import { COMPOSER_ACTIONS, appendToken, insertToken, matches, triggerAt, type Trigger } from "@/lib/design/composer";
import { AgentShape } from "./AgentMark";
import { useT } from "./PrefsProvider";

interface Suggestion {
  token: string;
  label: string;
  agent?: (typeof AGENTS)[number]["id"];
}

/**
 * The message box of a thread. "@" opens the list of agents, "/" at the start of a line opens the actions;
 * arrow keys move in the list, Enter or Tab picks, Escape closes. Enter sends, Shift+Enter breaks the line.
 */
export function AgentComposer({
  onSend,
  quick = [],
  placeholder,
  disabled = false,
  note,
  askFirst,
}: {
  onSend: (text: string) => void | Promise<void>;
  /** Tokens offered as chips under the box, like "@Copywriter" or "/score". */
  quick?: string[];
  placeholder?: string;
  disabled?: boolean;
  /** A short line at the right, like "Compliance reads first". */
  note?: string;
  /** The "Ask before acting" switch: on, the crew waits for a confirmation before each model call. */
  askFirst?: { on: boolean; onChange: (on: boolean) => void };
}) {
  const t = useT();
  const id = useId();
  const box = useRef<HTMLTextAreaElement>(null);
  const [text, setText] = useState("");
  const [trigger, setTrigger] = useState<Trigger | null>(null);
  const [active, setActive] = useState(0);

  const suggestions: Suggestion[] = !trigger
    ? []
    : trigger.kind === "@"
      ? AGENTS.filter((a) => matches(trigger.query, a.handle, a.name)).map((a) => ({ token: a.handle, label: a.name, agent: a.id }))
      : COMPOSER_ACTIONS.filter((a) => matches(trigger.query, a.name)).map((a) => ({ token: a.name, label: t(a.labelKey) }));
  const open = suggestions.length > 0;

  function update(value: string, caret: number) {
    setText(value);
    setTrigger(triggerAt(value, caret));
    setActive(0);
  }

  function pick(s: Suggestion) {
    if (!trigger) return;
    const next = insertToken(text, trigger, s.token);
    setText(next.text);
    setTrigger(null);
    requestAnimationFrame(() => {
      box.current?.focus();
      box.current?.setSelectionRange(next.caret, next.caret);
    });
  }

  async function submit(e?: FormEvent) {
    e?.preventDefault();
    const value = text.trim();
    if (!value || disabled) return;
    await onSend(value);
    setText("");
    setTrigger(null);
  }

  function onKey(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.nativeEvent.isComposing) return; // the Enter of an IME commits its text, nothing else
    if (open) {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        setActive((i) => (i + (e.key === "ArrowDown" ? 1 : -1) + suggestions.length) % suggestions.length);
        return;
      }
      if (e.key === "Enter" || e.key === "Tab") {
        e.preventDefault();
        pick(suggestions[active]!);
        return;
      }
      if (e.key === "Escape") {
        e.preventDefault();
        setTrigger(null);
        return;
      }
    }
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      void submit();
    }
  }

  return (
    <form onSubmit={submit} className="relative">
      <div className="flex flex-col gap-2 rounded-2xl border border-line-2 bg-panel px-3 py-2.5">
        <label htmlFor={`${id}-box`} className="sr-only">
          {t("composer.label")}
        </label>
        <textarea
          ref={box}
          id={`${id}-box`}
          rows={2}
          value={text}
          disabled={disabled}
          placeholder={placeholder ?? t("composer.placeholder")}
          onChange={(e) => update(e.target.value, e.target.selectionStart)}
          onKeyDown={onKey}
          onBlur={() => setTimeout(() => setTrigger(null), 120)}
          role="combobox"
          aria-autocomplete="list"
          aria-expanded={open}
          aria-controls={`${id}-list`}
          aria-activedescendant={open ? `${id}-opt-${active}` : undefined}
          className="w-full resize-none border-0 bg-transparent px-0.5 py-1 text-sm leading-normal text-ink"
        />
        <div className="flex flex-wrap items-center gap-1.5">
          {quick.map((q) => (
            <button
              key={q}
              type="button"
              onClick={() => {
                setText((v) => appendToken(v, q));
                box.current?.focus();
              }}
              className="h-7 cursor-pointer rounded-lg border border-line px-2 font-mono text-xs text-ink transition-colors duration-150 hover:bg-hover"
            >
              {q}
            </button>
          ))}
          <span className="flex-1" />
          {askFirst && (
            <label className="inline-flex cursor-pointer items-center gap-1.5 text-xs text-ink-2" title={t("composer.askFirstOn")}>
              <input type="checkbox" role="switch" checked={askFirst.on} disabled={disabled} onChange={(e) => askFirst.onChange(e.target.checked)} className="accent-signal" />
              {t("composer.askFirst")}
            </label>
          )}
          {note && (
            <span className="inline-flex items-center gap-1.5 text-xs text-ink-3">
              <AgentShape agent="compliance" size={13} />
              {note}
            </span>
          )}
          <button
            type="submit"
            aria-label={t("composer.send")}
            disabled={disabled || !text.trim()}
            className="flex h-9 w-9 cursor-pointer items-center justify-center rounded-[10px] bg-signal text-on-signal transition-[filter] duration-150 hover:brightness-105 disabled:cursor-not-allowed disabled:opacity-50"
          >
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
              <path d="M12 19V5" />
              <path d="m5 12 7-7 7 7" />
            </svg>
          </button>
        </div>
      </div>
      <ul
        id={`${id}-list`}
        role="listbox"
        aria-label={t("composer.suggestions")}
        hidden={!open}
        className="absolute bottom-full left-0 z-10 m-0 mb-2 w-72 max-w-full list-none rounded-xl border border-line-2 bg-panel p-1 shadow-[0_10px_30px_rgba(0,0,0,.25)]"
      >
        {suggestions.map((s, i) => (
          <li
            key={s.token}
            id={`${id}-opt-${i}`}
            role="option"
            aria-selected={i === active}
            onMouseDown={(e) => {
              e.preventDefault();
              pick(s);
            }}
            className={`flex cursor-pointer items-center gap-2 rounded-lg px-2.5 py-2 text-[13px] ${i === active ? "bg-hover text-ink" : "text-ink-2"}`}
          >
            {s.agent && <AgentShape agent={s.agent} size={12} />}
            <span className="font-mono text-ink">
              {trigger?.kind}
              {s.token}
            </span>
            {!s.agent && <span className="truncate">{s.label}</span>}
          </li>
        ))}
      </ul>
    </form>
  );
}
