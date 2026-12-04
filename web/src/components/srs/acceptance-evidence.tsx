"use client";

import { useQueryClient } from "@tanstack/react-query";
import { ExternalLink, FileText, Image as ImageIcon } from "lucide-react";
import { useTranslations } from "next-intl";
import { useState } from "react";

import { useOutputViewer } from "@/components/data/output-strip";
import { notify } from "@/components/feedback/toast";
import { projectHref } from "@/components/shell/nav";
import { browserApi } from "@/lib/api/browser";
import type { RunOutput } from "@/lib/outputs";

import { type SrsEvidence, runOutputsQuery } from "./acceptance-api";
import { evidenceName, evidenceUrl } from "./acceptance-model";

const CHIP =
  "inline-flex h-8 max-w-full min-w-0 cursor-pointer items-center gap-1.5 rounded-sm border bg-card px-2 text-[13px] transition-colors hover:bg-accent focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring max-md:min-h-11";

/** A run's output a result names: opens the viewer over the file, read from the run's outputs when it is clicked. */
function OutputEvidence({ project, evidence }: { project: string; evidence: SrsEvidence }) {
  const t = useTranslations("srs.acceptance");
  const client = useQueryClient();
  const [list, setList] = useState<RunOutput[]>([]);
  const viewer = useOutputViewer(list);
  const [busy, setBusy] = useState(false);
  const name = evidenceName(evidence);
  const open = async () => {
    if (busy || evidence.run_id === null || evidence.run_id === undefined) return;
    setBusy(true);
    try {
      const outputs = await client.fetchQuery({ ...runOutputsQuery(browserApi, project, evidence.run_id), staleTime: 60_000 });
      const found = outputs.outputs.filter((output) => String(output.id) === evidence.ref);
      if (found.length === 0) {
        notify({ tone: "error", text: t("outputGone", { name }) });
        return;
      }
      setList(found);
      viewer.open(found[0]?.id ?? null);
    } catch {
      notify({ tone: "error", text: t("outputFailed", { name }) });
    } finally {
      setBusy(false);
    }
  };
  const Icon = /\.(png|jpe?g|gif|webp|svg)$/i.test(name) ? ImageIcon : FileText;
  return (
    <>
      <button type="button" className={CHIP} onClick={() => void open()} aria-busy={busy || undefined} data-testid="acceptance-evidence" data-kind="output">
        <Icon className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
        <span className="truncate">{name}</span>
      </button>
      {viewer.viewer}
    </>
  );
}

/**
 * The evidence of a result, one chip each: a link opens in a new tab, a run's output in the viewer (an image as it is,
 * a text file as text), the run it came of beside it. A file of the hub's blob store shows its name.
 */
export function EvidenceList({ project, evidence }: { project: string; evidence: readonly SrsEvidence[] }) {
  const t = useTranslations("srs.acceptance");
  return (
    <ul className="flex min-w-0 flex-wrap items-center gap-1.5" aria-label={t("evidence")} data-testid="acceptance-evidence-list">
      {evidence.map((piece) => {
        const href = piece.kind === "url" ? evidenceUrl(piece.ref) : null;
        return (
          <li key={`${piece.kind}-${piece.ref}`} className="min-w-0">
            {piece.kind === "output" ? (
              <OutputEvidence project={project} evidence={piece} />
            ) : href ? (
              <a href={href} target="_blank" rel="noopener noreferrer" className={CHIP} data-testid="acceptance-evidence" data-kind="url">
                <ExternalLink className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                <span className="truncate">{evidenceName(piece)}</span>
                <span className="sr-only">{t("opensNewTab")}</span>
              </a>
            ) : (
              <span className={`${CHIP} cursor-default hover:bg-card`} data-testid="acceptance-evidence" data-kind={piece.kind}>
                <FileText className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                <span className="truncate">{evidenceName(piece)}</span>
              </span>
            )}
          </li>
        );
      })}
    </ul>
  );
}

/** The run that made a result, as the link to its page. */
export function runLink(project: string, run: number) {
  return projectHref(project, `runs/${run}`);
}
