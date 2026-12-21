import { CheckSquare, ImageIcon, LockKeyhole, Square } from "lucide-react";
import type { Route } from "next";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { type ComponentPropsWithoutRef, type JSX, type ReactNode, useMemo } from "react";
import ReactMarkdown, { type Components, defaultUrlTransform, type Options } from "react-markdown";
import remarkGfm from "remark-gfm";

import { type MentionMark, remarkMentions } from "@/lib/mention-marks";
import { remarkCodeLinks, type SplitCodes } from "@/lib/remark-code-links";
import { remarkHtmlNotes } from "@/lib/remark-html-notes";
import { remarkTracked } from "@/lib/remark-tracked";
import { cn } from "@/lib/utils";

import { TrackedDel, TrackedIns } from "./tracked-marks";

const ALLOWED = [
  "p",
  "h1",
  "h2",
  "h3",
  "h4",
  "h5",
  "h6",
  "ul",
  "ol",
  "li",
  "blockquote",
  "pre",
  "code",
  "em",
  "strong",
  "del",
  "a",
  "hr",
  "br",
  "table",
  "thead",
  "tbody",
  "tr",
  "th",
  "td",
  "input",
  "img",
  "sup",
  "section",
];

// Raw HTML never becomes markup here, so a span comes from remarkMentions alone, an ins from remarkTracked alone.
const MENTION_ALLOWED = [...ALLOWED, "span"];

const SAFE_LINK = /^(https?:|mailto:|#)/i;
const HUB_PATH = /^\/(?![/\\\t\n\r])/;
const LINK_CLASS = "font-medium text-brand underline underline-offset-4 hover:no-underline";

function safeHref(href: string | undefined): string | null {
  if (!href) return null;
  const cleaned = defaultUrlTransform(href);
  return cleaned && (SAFE_LINK.test(cleaned) || HUB_PATH.test(cleaned)) ? cleaned : null;
}

type Props<T extends keyof JSX.IntrinsicElements> = ComponentPropsWithoutRef<T> & { node?: unknown };

function heading(level: 2 | 3 | 4 | 5 | 6, className: string) {
  const Tag = `h${level}` as const;
  return function Heading({ node: _node, className: extra, ...props }: Props<"h3">) {
    return <Tag className={cn("scroll-mt-20 font-semibold tracking-tight text-foreground", className, extra)} {...props} />;
  };
}

function MarkdownLink({ node: _node, href, children, className, ...props }: Props<"a">) {
  const t = useTranslations("memories.markdown");
  const target = safeHref(href);
  if (!target) {
    return (
      <span className="underline decoration-dotted underline-offset-4" title={t("inertLink", { target: href ?? "" })}>
        {children}
      </span>
    );
  }
  if (HUB_PATH.test(target)) {
    return (
      <Link href={target as Route} className={cn(LINK_CLASS, className)} {...props}>
        {children}
      </Link>
    );
  }
  const external = /^https?:/i.test(target);
  return (
    <a
      {...props}
      href={target}
      className={cn(LINK_CLASS, className)}
      {...(external ? { rel: "noopener noreferrer nofollow", target: "_blank" } : {})}
    >
      {children}
      {external ? <span className="sr-only"> {t("newTab")}</span> : null}
    </a>
  );
}

function MarkdownImage({ src, alt }: Props<"img">) {
  const t = useTranslations("memories.markdown");
  const label = alt ? t("image", { alt }) : t("imageNoAlt");
  const target = typeof src === "string" ? safeHref(src) : null;
  const content = (
    <>
      <ImageIcon className="size-3.5 shrink-0" aria-hidden="true" />
      {label}
    </>
  );
  const chip = "inline-flex items-center gap-1 rounded border border-dashed px-1.5 py-0.5 text-xs";
  return target && /^https?:/i.test(target) ? (
    <a href={target} rel="noopener noreferrer nofollow" target="_blank" className={cn(chip, "text-brand")}>
      {content}
      <span className="sr-only"> {t("newTab")}</span>
    </a>
  ) : (
    <span className={cn(chip, "text-muted-foreground")}>{content}</span>
  );
}

function HeldImage({ url, alt, title }: { url: string; alt: string; title?: string }) {
  return (
    <span className="my-4 block" data-testid="markdown-image">
      {/* eslint-disable-next-line @next/next/no-img-element -- the hub serves the bytes; nothing to optimise here */}
      <img src={url} alt={alt} loading="lazy" decoding="async" className="h-auto max-w-full rounded-md border border-border" />
      {title ? <span className="mt-1.5 block text-xs text-muted-foreground">{title}</span> : null}
    </span>
  );
}

function TaskBox({ checked }: Props<"input">) {
  const t = useTranslations("memories.markdown");
  const Icon = checked ? CheckSquare : Square;
  return (
    <span className="mr-1.5 inline-flex align-[-2px]">
      <Icon className="size-4 text-muted-foreground" aria-hidden="true" />
      <span className="sr-only">{checked ? t("taskDone") : t("taskOpen")}</span>
    </span>
  );
}

function Pre({ node: _node, className, ...props }: Props<"pre">) {
  const t = useTranslations("memories.markdown");
  return (
    <pre
      tabIndex={0}
      aria-label={t("codeBlock")}
      className={cn(
        "my-4 overflow-x-auto rounded-md border bg-muted/50 p-3 font-mono text-xs leading-relaxed text-foreground",
        className,
      )}
      {...props}
    />
  );
}

function MarkdownTable({ node: _node, className, ...props }: Props<"table">) {
  const t = useTranslations("memories.markdown");
  return (
    <div role="region" aria-label={t("table")} tabIndex={0} className="my-4 overflow-x-auto rounded-md border">
      <table className={cn("w-full border-collapse text-sm [overflow-wrap:normal]", className)} {...props} />
    </div>
  );
}

const COMPONENTS: Components = {
  h1: heading(3, "mt-6 mb-3 text-lg first:mt-0"),
  h2: heading(4, "mt-6 mb-2 text-base first:mt-0"),
  h3: heading(5, "mt-5 mb-2 text-sm first:mt-0"),
  h4: heading(6, "mt-4 mb-2 text-sm first:mt-0"),
  h5: heading(6, "mt-4 mb-2 text-sm first:mt-0"),
  h6: heading(6, "mt-4 mb-2 text-sm text-muted-foreground first:mt-0"),
  p: ({ node: _node, ...props }) => <p className="my-3 leading-relaxed first:mt-0 last:mb-0" {...props} />,
  ul: ({ node: _node, className, ...props }) => (
    <ul
      className={cn(
        "my-3 list-disc space-y-1 pl-6 marker:text-muted-foreground",
        className?.includes("contains-task-list") && "list-none pl-1",
        className,
      )}
      {...props}
    />
  ),
  ol: ({ node: _node, className, ...props }) => (
    <ol className={cn("my-3 list-decimal space-y-1 pl-6 marker:text-muted-foreground", className)} {...props} />
  ),
  li: ({ node: _node, ...props }) => <li className="leading-relaxed" {...props} />,
  blockquote: ({ node: _node, ...props }) => (
    <blockquote className="my-4 border-l-2 border-brand/40 pl-4 text-muted-foreground" {...props} />
  ),
  pre: Pre,
  code: ({ node: _node, className, ...props }) => (
    <code
      className={cn(
        "rounded bg-muted px-1 py-0.5 font-mono text-[0.85em] [overflow-wrap:anywhere]",
        "[pre_&]:bg-transparent [pre_&]:p-0 [pre_&]:[overflow-wrap:normal]",
        className,
      )}
      {...props}
    />
  ),
  a: MarkdownLink,
  img: MarkdownImage,
  input: TaskBox,
  hr: () => <hr className="my-6 border-border" />,
  table: MarkdownTable,
  th: ({ node: _node, ...props }) => (
    <th className="border-b bg-muted/50 px-3 py-2 text-left text-xs font-medium text-muted-foreground" {...props} />
  ),
  td: ({ node: _node, ...props }) => <td className="border-b px-3 py-2 align-top" {...props} />,
  section: ({ node: _node, ...props }) => (
    <section className="mt-6 border-t pt-4 text-xs text-muted-foreground" {...props} />
  ),
};

function CodeOrLink({ node, href, children, ...props }: Props<"a"> & { "data-code"?: string }) {
  if (props["data-code"] === undefined || !href) return <MarkdownLink node={node} href={href} {...props}>{children}</MarkdownLink>;
  return (
    <Link href={href as Route} className="font-mono text-[0.92em] whitespace-nowrap text-brand underline decoration-brand/40 underline-offset-2 hover:text-brand-hover">
      {children}
    </Link>
  );
}

function Mention({ node: _node, className: _className, ...props }: Props<"span">) {
  if ((props as Record<string, unknown>)["data-secret"] !== undefined) {
    return (
      <span {...props} className="inline-flex items-center gap-1 rounded-xs bg-muted px-1 font-mono text-xs text-muted-foreground" data-testid="message-secret">
        <LockKeyhole className="size-3" aria-hidden />
        {props.children}
      </span>
    );
  }
  return <span {...props} className="rounded-xs bg-brand/10 px-0.5 font-medium text-brand" data-testid="message-mention" />;
}

const PAGE_HEADINGS: Components = {
  h1: heading(2, "mt-8 mb-3 text-lg first:mt-0"),
  h2: heading(2, "mt-8 mb-3 text-lg first:mt-0"),
  h3: heading(3, "mt-6 mb-2 text-base first:mt-0"),
  h4: heading(4, "mt-5 mb-2 text-sm first:mt-0"),
  h5: heading(5, "mt-4 mb-2 text-sm first:mt-0"),
  h6: heading(6, "mt-4 mb-2 text-sm text-muted-foreground first:mt-0"),
};

export function SafeMarkdown({
  children,
  className,
  testId = "memory-markdown",
  images,
  variant = "card",
  mentions,
  tracked = false,
  codes,
}: {
  children: string;
  className?: string;
  testId?: string;
  images?: (src: string) => string | null;
  variant?: "card" | "page";
  mentions?: readonly MentionMark[];
  tracked?: boolean;
  codes?: SplitCodes;
}): ReactNode {
  const components = useMemo<Components>(() => {
    const base: Components = variant === "page" ? { ...COMPONENTS, ...PAGE_HEADINGS } : COMPONENTS;
    const marked: Components = tracked ? { ...base, ins: TrackedIns, del: TrackedDel } : base;
    const named: Components = mentions ? { ...marked, span: Mention } : marked;
    const found: Components = codes ? { ...named, a: CodeOrLink } : named;
    if (!images) return found;
    return {
      ...found,
      img: function Image(props: Props<"img">) {
        const url = typeof props.src === "string" ? images(props.src) : null;
        return url ? <HeldImage url={url} alt={props.alt ?? ""} title={props.title} /> : <MarkdownImage {...props} />;
      },
    };
  }, [images, variant, mentions, tracked, codes]);
  const plugins = useMemo<NonNullable<Options["remarkPlugins"]>>(
    () => {
      const list: NonNullable<Options["remarkPlugins"]> = [remarkGfm, remarkHtmlNotes];
      if (mentions) list.push([remarkMentions, mentions]);
      if (codes) list.push([remarkCodeLinks, codes]);
      if (tracked) list.push(remarkTracked);
      return list;
    },
    [mentions, tracked, codes],
  );
  const allowed = useMemo(() => {
    const base = mentions ? MENTION_ALLOWED : ALLOWED;
    return tracked ? [...base, "ins"] : base;
  }, [mentions, tracked]);
  return (
    <div className={cn("text-sm text-foreground [overflow-wrap:anywhere]", className)} data-testid={testId}>
      <ReactMarkdown
        remarkPlugins={plugins}
        components={components}
        allowedElements={allowed}
        unwrapDisallowed
        urlTransform={(url) => defaultUrlTransform(url)}
      >
        {children}
      </ReactMarkdown>
    </div>
  );
}
