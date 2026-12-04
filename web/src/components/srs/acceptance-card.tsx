"use client";

import { Ban, CircleCheck, CircleDashed, CircleSlash, CircleX, ClipboardCheck, Eraser } from "lucide-react";
import { useTranslations } from "next-intl";
import { useState } from "react";

import { Identifier, RunRef } from "@/components/data/identifier";
import { When } from "@/components/data/when";
import { ConfirmAction } from "@/components/feedback/confirm-action";
import { useWriteFailure } from "@/components/feedback/notice";
import { notify } from "@/components/feedback/toast";
import { QueryView, useHubQuery } from "@/components/states/query-view";
import { ListSkeleton } from "@/components/states/states";
import { type StatusLook, StatusPill } from "@/components/status/status-badge";
import { Button } from "@/components/ui/button";
import { browserApi } from "@/lib/api/browser";

import { type CriterionState, clearAcceptance, type SrsAcceptanceResult, type SrsCriterion, srsAcceptanceQuery } from "./acceptance-api";
import { EvidenceList, runLink } from "./acceptance-evidence";
import { type FormTarget, RecordForm, WaiveForm } from "./acceptance-forms";
import { STATE_ORDER } from "./acceptance-model";
import { signInAgainOn401, useDocumentRefresh } from "./hooks";

/** The states of a criterion: green when passed, red when failed, an outline when waived, grey while unchecked. */
export const CRITERION_LOOKS = {
  unchecked: { tone: "neutral", icon: CircleDashed },
  passed: { tone: "success", icon: CircleCheck },
  failed: { tone: "danger", icon: CircleX },
  waived: { tone: "outline", icon: CircleSlash },
} as const satisfies Record<CriterionState, StatusLook>;

export function CriterionBadge({ state }: { state: CriterionState }) {
  const t = useTranslations("srs.acceptance.state");
  return <StatusPill look={CRITERION_LOOKS[state]} label={t(state)} data-status={state} data-testid="acceptance-state" />;
}

/** Who recorded a result, when and where it was checked; the run that made it beside it. */
function ResultLine({ project, result }: { project: string; result: SrsAcceptanceResult }) {
  const t = useTranslations("srs.acceptance");
  return (
    <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground">
      <span className="font-medium text-foreground">{result.recorded_by}</span>
      {result.run_id ? <RunRef id={result.run_id} href={runLink(project, result.run_id)} label={t("openRun", { id: result.run_id })} /> : null}
      <When value={result.created_at} short />
      {result.environment ? <span className="[overflow-wrap:anywhere]">{result.environment}</span> : null}
    </p>
  );
}

type Mode = "record" | "waive" | null;

function CriterionRow({ target, criterion, writer, done }: { target: Omit<FormTarget, "criterion">; criterion: SrsCriterion; writer: boolean; done: () => Promise<void> }) {
  const t = useTranslations("srs.acceptance");
  const failure = useWriteFailure();
  const [mode, setMode] = useState<Mode>(null);
  const [clearing, setClearing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [refusal, setRefusal] = useState<ReturnType<typeof failure> | null>(null);
  const { result } = criterion;
  const full = { ...target, criterion: criterion.id };
  const close = () => setMode(null);

  const clear = async () => {
    setBusy(true);
    setRefusal(null);
    try {
      await clearAcceptance(browserApi(), full, target.version, "");
      await done();
      setClearing(false);
      notify({ tone: "success", text: t("cleared", { id: criterion.id }) });
    } catch (error) {
      signInAgainOn401(error);
      setRefusal(failure(error));
    } finally {
      setBusy(false);
    }
  };

  return (
    <li className="flex min-w-0 flex-col gap-2 py-3" data-testid="acceptance-criterion" data-criterion={criterion.id} data-state={criterion.state}>
      <div className="flex min-w-0 flex-wrap items-start gap-x-2 gap-y-1.5">
        <Identifier value={criterion.id} />
        <CriterionBadge state={criterion.state} />
        <p className="min-w-0 basis-full text-sm [overflow-wrap:anywhere] md:basis-0 md:grow">{criterion.text}</p>
      </div>
      {result ? (
        <div className="flex min-w-0 flex-col gap-2 pl-0 md:pl-1">
          <ResultLine project={target.project} result={result} />
          {result.note ? <p className="text-[13px] [overflow-wrap:anywhere]">{result.note}</p> : null}
          {result.evidence.length > 0 ? <EvidenceList project={target.project} evidence={result.evidence} /> : null}
        </div>
      ) : null}
      {writer && mode === null ? (
        <div className="flex flex-wrap items-center gap-2">
          <Button type="button" variant="secondary" size="sm" onClick={() => setMode("record")} data-testid="acceptance-record">
            <ClipboardCheck aria-hidden="true" />
            {t("record")}
          </Button>
          {criterion.state !== "waived" ? (
            <Button type="button" variant="secondary" size="sm" onClick={() => setMode("waive")} data-testid="acceptance-waive">
              <Ban aria-hidden="true" />
              {t("waive")}
            </Button>
          ) : null}
          {result ? (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => {
                setRefusal(null);
                setClearing(true);
              }}
              data-testid="acceptance-clear"
            >
              <Eraser aria-hidden="true" />
              {t("clear")}
            </Button>
          ) : null}
        </div>
      ) : null}
      {writer && mode === "record" ? <RecordForm target={full} done={done} close={close} /> : null}
      {writer && mode === "waive" ? <WaiveForm target={full} done={done} close={close} /> : null}
      <ConfirmAction
        open={clearing}
        onOpenChange={setClearing}
        title={t("clearTitle", { id: criterion.id })}
        description={<p className="[overflow-wrap:anywhere]">{criterion.text}</p>}
        confirmLabel={t("clearConfirm")}
        pendingLabel={t("clearing")}
        cancelLabel={t("cancel")}
        pending={busy}
        error={refusal}
        onConfirm={() => void clear()}
        testId="acceptance-clear-dialog"
      />
    </li>
  );
}

/** The results that are history: cleared, replaced or of words the version no longer has, newest first. */
function History({ project, history }: { project: string; history: readonly SrsAcceptanceResult[] }) {
  const t = useTranslations("srs.acceptance");
  const outcomes = useTranslations("srs.acceptance.state");
  if (history.length === 0) return null;
  return (
    <details className="group border-t pt-3" data-testid="acceptance-history">
      <summary className="inline-flex min-h-8 cursor-pointer items-center text-[13px] font-medium text-muted-foreground hover:text-foreground max-md:min-h-11">
        {t("history", { count: history.length })}
      </summary>
      <ul className="mt-2 flex flex-col divide-y" role="list">
        {history.map((result) => (
          <li key={result.id} className="flex min-w-0 flex-col gap-1.5 py-2" data-outcome={result.outcome}>
            <div className="flex min-w-0 flex-wrap items-baseline gap-x-2 gap-y-1 text-[13px]">
              <Identifier value={result.criterion} />
              <span className="font-medium">{outcomes(result.outcome === "cleared" ? "unchecked" : result.outcome)}</span>
              <span className="text-muted-foreground">{t("onVersion", { version: result.version })}</span>
              <span className="min-w-0 text-muted-foreground [overflow-wrap:anywhere]">{result.words}</span>
            </div>
            <ResultLine project={project} result={result} />
            {result.evidence.length > 0 ? <EvidenceList project={project} evidence={result.evidence} /> : null}
          </li>
        ))}
      </ul>
    </details>
  );
}

/**
 * The acceptance criteria of a use case in the version the page shows, ac1 and up, each with its state and, when it has
 * one, the result: who recorded it, when, where it was checked, the evidence to open. A writer records passed or failed
 * with evidence and the environment, clears a result or waives the criterion with a reason; a reader only reads. A use
 * case with no criteria shows no card. Failed ones come first.
 */
export function AcceptanceCard({ project, slug, itemRef, version, writer }: { project: string; slug: string; itemRef: string; version: number; writer: boolean }) {
  const t = useTranslations("srs.acceptance");
  const state = useHubQuery(srsAcceptanceQuery(browserApi, project, slug, itemRef, version));
  const done = useDocumentRefresh(project, slug);
  return (
    <QueryView state={state} loading={<ListSkeleton rows={2} />}>
      {(found) =>
        found.criteria.length === 0 ? null : (
          <section className="flex min-w-0 flex-col gap-1" aria-labelledby="srs-acceptance-title" data-testid="srs-acceptance">
            <h2 id="srs-acceptance-title" className="text-[15px] leading-[22px] font-semibold">
              {t("title")}
            </h2>
            <ul className="flex min-w-0 flex-col divide-y rounded-md border bg-card px-4" role="list">
              {[...found.criteria]
                .sort((a, b) => STATE_ORDER[a.state] - STATE_ORDER[b.state] || a.id.localeCompare(b.id, undefined, { numeric: true }))
                .map((criterion) => (
                  <CriterionRow key={criterion.id} target={{ project, slug, ref: itemRef, version }} criterion={criterion} writer={writer} done={done} />
                ))}
            </ul>
            <History project={project} history={found.history} />
          </section>
        )
      }
    </QueryView>
  );
}
