"use client";

import { useState, type ReactNode } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { useT } from "./PrefsProvider";

// What an agent writes, as Markdown: headings, emphasis, lists, tables (GitHub's), quotes and code. No HTML of the
// text is rendered (react-markdown skips raw HTML), and links open outside the app.

const components: Components = {
  h1: ({ children }) => <h3 className="mb-1.5 mt-3 text-[15px] font-semibold first:mt-0">{children}</h3>,
  h2: ({ children }) => <h4 className="mb-1.5 mt-3 text-sm font-semibold first:mt-0">{children}</h4>,
  h3: ({ children }) => <h5 className="mb-1 mt-2.5 text-sm font-semibold first:mt-0">{children}</h5>,
  h4: ({ children }) => <h6 className="mb-1 mt-2 text-[13px] font-semibold text-ink-2 first:mt-0">{children}</h6>,
  p: ({ children }) => <p className="my-1.5 first:mt-0 last:mb-0">{children}</p>,
  ul: ({ children }) => <ul className="my-1.5 list-disc space-y-0.5 pl-5">{children}</ul>,
  ol: ({ children }) => <ol className="my-1.5 list-decimal space-y-0.5 pl-5">{children}</ol>,
  blockquote: ({ children }) => <blockquote className="my-2 border-l-2 border-line-2 pl-3 text-ink-2">{children}</blockquote>,
  hr: () => <hr className="my-3 border-0 border-t border-line" />,
  a: ({ href, children }) => (
    <a href={href} target="_blank" rel="noopener noreferrer" className="text-signal-ink underline underline-offset-2">
      {children}
    </a>
  ),
  code: ({ children }) => <code className="rounded bg-panel-2 px-1 py-px font-mono text-[12px]">{children}</code>,
  pre: ({ children }) => <pre className="my-2 overflow-x-auto rounded-lg bg-panel-2 p-3 font-mono text-[12px] [&_code]:bg-transparent [&_code]:p-0">{children}</pre>,
  table: ({ children }) => (
    <div className="my-2 overflow-x-auto rounded-lg border border-line">
      <table className="w-full border-collapse text-[13px]">{children}</table>
    </div>
  ),
  th: ({ children }) => <th className="border-b border-line bg-panel-2 px-2.5 py-1.5 text-left align-top font-semibold">{children}</th>,
  td: ({ children }) => <td className="border-b border-line px-2.5 py-1.5 align-top">{children}</td>,
};

/** On the paper sheet of a document: the same blocks in the paper's own colours. */
const paperComponents: Components = {
  ...components,
  blockquote: ({ children }) => <blockquote className="my-2 border-l-2 border-paper-line pl-3 text-paper-ink-2">{children}</blockquote>,
  hr: () => <hr className="my-3 border-0 border-t border-paper-line" />,
  a: ({ href, children }) => (
    <a href={href} target="_blank" rel="noopener noreferrer" className="underline underline-offset-2">
      {children}
    </a>
  ),
  code: ({ children }) => <code className="rounded bg-paper-line/50 px-1 py-px font-mono text-[12px]">{children}</code>,
  pre: ({ children }) => <pre className="my-2 overflow-x-auto rounded-lg bg-paper-line/50 p-3 font-mono text-[12px] [&_code]:bg-transparent [&_code]:p-0">{children}</pre>,
  table: ({ children }) => (
    <div className="my-2 overflow-x-auto rounded-lg border border-paper-line">
      <table className="w-full border-collapse text-[13px]">{children}</table>
    </div>
  ),
  th: ({ children }) => <th className="border-b border-paper-line bg-paper-line/50 px-2.5 py-1.5 text-left align-top font-semibold">{children}</th>,
  td: ({ children }) => <td className="border-b border-paper-line px-2.5 py-1.5 align-top">{children}</td>,
};

/** The hub's evidence line that opens a task run's output: run #N on the hub (runtime, attempt n). */
const RUN_LINE = /^run #\d+ on the hub \([^)]*\)\.\s*\n/;

export function Markdown({ text, className = "", paper = false }: { text: string; className?: string; paper?: boolean }) {
  return (
    <div className={`min-w-0 break-words text-sm leading-relaxed ${className}`}>
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={paper ? paperComponents : components}>
        {text.replace(RUN_LINE, "")}
      </ReactMarkdown>
    </div>
  );
}

/** A long Markdown output shown to a height, with a button that opens the rest and folds it again. */
export function FoldedMarkdown({ text, foldAt = 1400 }: { text: string; foldAt?: number }): ReactNode {
  const t = useT();
  const [open, setOpen] = useState(false);
  const long = text.length > foldAt;
  return (
    <div>
      <div className={long && !open ? "relative max-h-72 overflow-hidden" : ""}>
        <Markdown text={text} />
        {long && !open && <div aria-hidden className="pointer-events-none absolute inset-x-0 bottom-0 h-16 bg-gradient-to-t from-bg to-transparent" />}
      </div>
      {long && (
        <button type="button" onClick={() => setOpen((o) => !o)} aria-expanded={open} className="mt-1.5 cursor-pointer text-[13px] font-semibold text-signal-ink hover:underline">
          {open ? t("thread.showLess") : t("thread.showMore")}
        </button>
      )}
    </div>
  );
}
