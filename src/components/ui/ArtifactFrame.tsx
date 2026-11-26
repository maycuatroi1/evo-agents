import type { ReactNode } from "react";

/**
 * An artifact as a light paper sheet on the dark workspace: the title row in the workspace's colours, then the
 * sheet. The content is the campaign's own and is shown in the language it was written in (set `lang`).
 */
export function ArtifactFrame({
  title,
  version,
  meta,
  tools,
  lang,
  children,
}: {
  title: string;
  version?: string;
  meta?: string;
  tools?: ReactNode;
  lang?: string;
  children: ReactNode;
}) {
  return (
    <section aria-label={title} className="flex min-w-0 flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="m-0 text-[15px] font-semibold">{title}</h2>
        {version && <span className="rounded-md border border-line-2 px-[7px] py-[3px] font-mono text-[11px] text-ink-2">{version}</span>}
        {meta && <span className="text-xs text-ink-3">{meta}</span>}
        {tools && <span className="ml-auto flex gap-2">{tools}</span>}
      </div>
      <article
        lang={lang}
        className="flex flex-col gap-4 rounded-xl border border-paper-line bg-paper px-6 py-7 text-paper-ink shadow-[0_10px_30px_rgba(0,0,0,.18)] sm:px-8"
      >
        {children}
      </article>
    </section>
  );
}

/** The small mono heading of a section of the sheet: THE ANGLE, INSIGHT. */
export function PaperLabel({ children }: { children: ReactNode }) {
  return <div className="font-mono text-[11px] uppercase tracking-[.14em] text-paper-ink-2">{children}</div>;
}
