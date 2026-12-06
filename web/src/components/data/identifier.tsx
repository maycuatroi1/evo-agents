"use client";

import { Check, Copy } from "lucide-react";
import type { Route } from "next";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { type ComponentProps, type ReactNode, type RefObject, useEffect, useRef, useState } from "react";

import { notify } from "@/components/feedback/toast";
import { cn } from "@/lib/utils";

export const NAME_LINK = "font-medium text-foreground transition-colors hover:text-brand";

const CHIP =
  "inline-flex h-5 max-w-full min-w-0 items-center rounded-xs bg-surface-sunken px-1.5 align-middle font-mono text-xs leading-4 whitespace-nowrap";

export type CopyState = "idle" | "copied" | "selected";

export function useClipboard(
  value: string,
  target: RefObject<HTMLElement | null> | null,
  words: { copied?: string; selected?: string } = {},
) {
  const t = useTranslations("identifier");
  const [state, setState] = useState<CopyState>("idle");
  useEffect(() => {
    if (state === "idle") return;
    const timer = setTimeout(() => setState("idle"), 2_000);
    return () => clearTimeout(timer);
  }, [state]);

  const select = (): boolean => {
    const node = target?.current;
    const selection = typeof window === "undefined" ? null : window.getSelection();
    if (!node || !selection) return false;
    const range = document.createRange();
    range.selectNodeContents(node);
    selection.removeAllRanges();
    selection.addRange(range);
    return true;
  };
  const copy = async () => {
    try {
      if (!navigator.clipboard) throw new Error("no clipboard");
      await navigator.clipboard.writeText(value);
      setState("copied");
      notify({ tone: "success", text: words.copied ?? t("copied", { value }) });
    } catch {
      if (select()) {
        setState("selected");
        notify({ tone: "info", text: words.selected ?? t("selected") });
      } else {
        notify({ tone: "info", text: t("refused") });
      }
    }
  };
  return { state, copy };
}

function CopyButton({ value, label, target }: { value: string; label: string; target: RefObject<HTMLElement | null> }) {
  const { state, copy } = useClipboard(value, target);
  return (
    <>
      <button
        type="button"
        onClick={() => void copy()}
        aria-label={label}
        title={label}
        data-testid="identifier-copy"
        className="relative inline-grid size-6 shrink-0 place-items-center rounded-xs text-fg-subtle transition-colors after:absolute after:-inset-2.5 hover:bg-accent hover:text-foreground md:after:hidden [&_svg]:size-3.5"
      >
        {state === "copied" ? <Check aria-hidden="true" /> : <Copy aria-hidden="true" />}
      </button>
    </>
  );
}

export function Identifier({
  value,
  children,
  href,
  externalHref,
  linkLabel,
  copy = false,
  copyLabel,
  title,
  className,
  testId,
  ...data
}: {
  value: string;
  children?: ReactNode;
  href?: Route;
  externalHref?: string | null;
  linkLabel?: string;
  copy?: boolean;
  copyLabel?: string;
  title?: string;
  className?: string;
  testId?: string;
} & { [key: `data-${string}`]: string | number | undefined }) {
  const t = useTranslations("identifier");
  const text = useRef<HTMLElement>(null);
  const shown = children ?? value;
  const external = externalHref && /^https?:\/\//i.test(externalHref) ? externalHref : null;
  const chip = external ? (
    <a
      ref={text as RefObject<HTMLAnchorElement | null>}
      href={external}
      target="_blank"
      rel="noopener noreferrer"
      aria-label={linkLabel}
      title={title}
      className={cn(CHIP, "text-foreground transition-colors hover:text-brand", className)}
      data-testid={testId}
      {...data}
    >
      <span className="truncate">{shown}</span>
    </a>
  ) : href ? (
    <Link
      ref={text as RefObject<HTMLAnchorElement | null>}
      href={href}
      aria-label={linkLabel}
      title={title}
      className={cn(CHIP, "text-foreground transition-colors hover:text-brand", className)}
      data-testid={testId}
      {...data}
    >
      <span className="truncate">{shown}</span>
    </Link>
  ) : (
    <span
      ref={text}
      title={title}
      className={cn(CHIP, "text-muted-foreground", className)}
      data-testid={testId}
      {...data}
    >
      <span className="truncate">{shown}</span>
    </span>
  );
  if (!copy) return chip;
  return (
    <span className="inline-flex max-w-full min-w-0 items-center gap-0.5 align-middle">
      {chip}
      <CopyButton value={value} label={copyLabel ?? t("copy", { value })} target={text} />
    </span>
  );
}

export function RunRef({
  id,
  href,
  label,
  className,
  ...data
}: {
  id: number;
  href?: Route;
  label?: string;
  className?: string;
} & { [key: `data-${string}`]: string | number | undefined }) {
  const style = "font-mono text-[13px] whitespace-nowrap tabular-nums";
  if (!href) {
    return (
      <span className={cn(style, "text-muted-foreground", className)} {...data}>
        #{id}
      </span>
    );
  }
  return (
    <Link
      href={href}
      aria-label={label}
      className={cn(style, "font-medium text-foreground transition-colors hover:text-brand", className)}
      {...data}
    >
      #{id}
    </Link>
  );
}

export function Tag({
  children,
  className,
  ...props
}: { children: ReactNode; className?: string } & Omit<ComponentProps<"span">, "children" | "className">) {
  return (
    <span
      data-slot="tag"
      className={cn(
        "inline-flex h-[18px] w-fit max-w-full shrink-0 items-center gap-1 rounded-xs bg-surface-sunken px-1.5 text-[11px] leading-none font-medium whitespace-nowrap text-muted-foreground [&>svg]:size-3 [&>svg]:shrink-0",
        className,
      )}
      {...props}
    >
      {children}
    </span>
  );
}
