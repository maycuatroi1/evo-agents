"use client";

import { useTranslations } from "next-intl";

import { cn } from "@/lib/utils";

import { lineReference, useComposerInsert } from "./composer-insert";
import { useRunViewer } from "./hooks";
import type { Run } from "./queries";
import { RunComposer } from "./run-composer";
import { runControls } from "./run-model";

/** A line number of the diff; with a composer on the page, a button that puts "File: path, Line: N" into it. */
export function LineNumber({ path, line, className }: { path: string; line: number | null | undefined; className: string }) {
  const t = useTranslations("runs.diff");
  const insert = useComposerInsert();
  if (line === null || line === undefined) return <td className={className} />;
  if (!insert) return <td className={className}>{line}</td>;
  return (
    <td className={cn(className, "p-0")}>
      <button
        type="button"
        onClick={() => insert(lineReference(path, line))}
        aria-label={t("quoteLine", { line, path })}
        className="block w-full cursor-pointer rounded-sm px-2 py-0.5 text-right hover:text-brand hover:underline focus-visible:outline-2 focus-visible:outline-ring"
        data-testid="diff-line-number"
      >
        {line}
      </button>
    </td>
  );
}

/**
 * The run's composer under its diff, for its owner while the run takes a message or a follow-up (Send follow-up once
 * it ended): a click on a line number puts "File: path, Line: N" into it.
 */
export function DiffComposer({ run }: { run: Run }) {
  const t = useTranslations("runs.diff");
  const controls = runControls(run, useRunViewer(run.project));
  if (!controls.message && !controls.followUp) return null;
  return (
    <section aria-label={t("composerLabel")} className="sticky bottom-0 rounded-md border bg-card p-3 shadow-raised" data-testid="diff-composer">
      <p className="text-xs text-muted-foreground">{t("composerHint")}</p>
      <RunComposer run={run} followUp={controls.followUp} />
    </section>
  );
}
