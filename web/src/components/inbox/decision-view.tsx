"use client";

import { CircleCheck } from "lucide-react";
import { useTranslations } from "next-intl";
import Link from "next/link";
import { type FormEvent, type KeyboardEvent, type Ref, useId, useState } from "react";

import { notify, notifyFailure } from "@/components/feedback/toast";
import { useNow } from "@/components/kg/use-now";
import { SafeMarkdown } from "@/components/memories/markdown";
import { planHref, stepHref } from "@/components/plans/links";
import { Prose } from "@/components/plans/prose";
import { durationParts } from "@/components/runs/model";
import { runHref } from "@/components/runs/queries";
import { utf8Bytes } from "@/components/runs/run-model";
import { Ago } from "@/components/workers/ago";
import { isSendShortcut } from "@/lib/keyboard";
import { cn } from "@/lib/utils";
import { isWait } from "@/lib/waits";

import { AnswerFormView, type AnswerFormState } from "./answer-form";
import { answerNotice } from "./answer-notice";
import { AnsweredBy, AnswerVia } from "./answered-by";
import { DecisionCategoryBadge, DecisionStatePill } from "./badges";
import { ContextFold } from "./context-fold";
import { useCredentialAnswer } from "./credential-decisions";
import { DecisionGrounds } from "./decision-grounds";
import { DecisionChannels } from "./decision-channels";
import { ClosedNote, DecisionFiles, DeliveryNote, NoFormNote } from "./decision-notes";
import { type HeadingLevel, OptionList, Question } from "./decision-options";
import { useAnswerDecision, useAnswerFailure, useDecisionRunTitle, useDecisionTerminalHref, useInboxViewer, useParksAt } from "./hooks";
import { type AnswerAccess, answerAccess, answerBody, answerProblem, mayBeRule, optionWaits, isHubDecision, runLinkWords, type AnswerProblem, chosenOption, initialOption, parkTiming } from "./model";
import { type Decision, MAX_ANSWER_BYTES } from "./queries";
import { WaitCard } from "./wait-card";

const HEAD_LINK =
  "rounded-xs font-medium text-foreground underline decoration-foreground/30 underline-offset-2 hover:text-brand hover:decoration-current";
const LINK = "text-brand underline-offset-4 hover:text-brand-hover hover:underline";

function useShortDuration() {
  const t = useTranslations("runs.duration");
  return (ms: number) => {
    const { hours, minutes } = durationParts(ms);
    if (hours > 0) return t("hours", { hours, minutes });
    return minutes > 0 ? t("minutes", { minutes }) : t("lessThanMinute");
  };
}

export function AskedTiming({ decision, parksAt, className = "ml-auto" }: { decision: Decision; parksAt: string | null; className?: string }) {
  const t = useTranslations("inbox.decision");
  const duration = useShortDuration();
  const counting = decision.state === "open" && decision.run_state === "waiting" && parksAt !== null;
  const now = useNow(counting);
  const timing = parkTiming(decision, parksAt, now);
  const held = decision.state === "open" ? (decision.held_at ?? null) : null;
  return (
    <span className={cn("inline-flex flex-wrap items-center gap-x-1 tabular-nums", className)} data-testid="decision-timing">
      <span>
        {t.rich("asked", { time: () => <Ago value={decision.asked_at} never="-" /> })}
        {timing ? "," : null}
      </span>
      {timing?.kind === "parksIn" ? (
        <span data-testid="decision-parks">{t("parksIn", { duration: duration(timing.ms) })}</span>
      ) : timing?.kind === "parked" ? (
        <span data-testid="decision-parks">{t.rich("parked", { time: () => <Ago value={timing.at} never="-" /> })}</span>
      ) : null}
      {held ? (
        <span data-testid="decision-held">
          {","} {t.rich("held", { time: () => <Ago value={held} never="-" /> })}
        </span>
      ) : null}
    </span>
  );
}

export function DecisionWhere({ decision, link, className }: { decision: Decision; link: string; className?: string }) {
  const t = useTranslations("inbox.decision");
  const title = useDecisionRunTitle(decision);
  return (
    <span className={cn("[overflow-wrap:anywhere]", className)} data-testid="decision-where">
      <span className="font-mono">{decision.project}</span>
      {" / "}
      {decision.plan_id === null ? (
        <span data-testid="decision-run-title">{title ?? t(decision.category === "triage" ? "triageRun" : decision.category === "release" ? "releaseRun" : "authorRun", { id: decision.run_id })}</span>
      ) : (
        <>
          <Link href={planHref(decision.project, decision.plan_id)} className={cn(link, "font-mono font-normal")} data-testid="decision-plan-link">
            {decision.plan_id}
          </Link>
          {decision.step_key !== null ? (
            <>
              {", "}
              <Link href={stepHref(decision.project, decision.plan_id, decision.step_key)} className={link} data-testid="decision-step-link">
                {t("stepLink", { key: decision.step_key })}
              </Link>
            </>
          ) : null}
        </>
      )}
    </span>
  );
}

function DecisionHead({ decision, where, access, parksAt }: { decision: Decision; where: "inbox" | "run"; access: AnswerAccess; parksAt: string | null }) {
  const t = useTranslations("inbox.decision");
  const open = decision.state === "open";
  return (
    <div
      className={cn(
        "flex flex-wrap items-center gap-x-2 gap-y-1.5 px-4 py-2.5 text-xs text-muted-foreground",
        open ? "bg-attention-soft" : "bg-surface-sunken",
      )}
      data-testid="decision-head"
    >
      <DecisionStatePill decision={decision} access={access} />
      <DecisionCategoryBadge category={decision.category} />
      {where === "inbox" ? (
        <>
          <Link href={runHref(decision.project, decision.run_id)} className={cn(HEAD_LINK, "tabular-nums")} data-testid="decision-run-link">
            {t(runLinkWords(decision), { id: decision.run_id })}
          </Link>
          <DecisionWhere decision={decision} link={HEAD_LINK} className="min-w-0" />
        </>
      ) : decision.plan_id !== null && decision.step_key !== null ? (
        <Link href={stepHref(decision.project, decision.plan_id, decision.step_key)} className={HEAD_LINK} data-testid="decision-step-link">
          {t("stepLink", { key: decision.step_key })}
        </Link>
      ) : null}
      {decision.state === "answered" ? (
        <span className="ml-auto" data-testid="decision-answered-by">
          <AnsweredBy decision={decision} />
          {decision.answered_at ? (
            <>
              {","} <Ago value={decision.answered_at} never="-" />
            </>
          ) : null}
        </span>
      ) : open ? (
        <AskedTiming decision={decision} parksAt={parksAt} />
      ) : null}
    </div>
  );
}

export function FoldedContext({ text, screen = false }: { text: string; screen?: boolean }) {
  return (
    <ContextFold text={text} screen={screen}>
      <SafeMarkdown testId="decision-context-markdown" className={cn("text-muted-foreground", screen ? "text-[15px] leading-[22px]" : "text-[13px]")}>
        {text}
      </SafeMarkdown>
    </ContextFold>
  );
}

export function AnswerSummary({ decision }: { decision: Decision }) {
  const t = useTranslations("inbox.decision");
  const option = chosenOption(decision);
  const resumed = decision.answer_run_id !== null && decision.answer_run_id !== decision.run_id ? decision.answer_run_id : null;
  return (
    <section aria-label={t("answerTitle")} className="flex flex-col gap-2" data-testid="decision-answer">
      {option ? (
        <p className="text-sm font-medium text-pretty [overflow-wrap:anywhere]" data-testid="decision-answer-option" data-key={option.key}>
          <CircleCheck className="mr-1.5 inline size-4 align-[-3px] text-success" aria-hidden="true" />
          <span className="sr-only">{t("answerOption")} </span>
          {option.label}
        </p>
      ) : null}
      <AnswerVia decision={decision} />
      {decision.answer_text ? (
        <div className="flex flex-col gap-0.5" data-testid="decision-answer-text">
          <span className="text-xs text-muted-foreground">{t("answerText")}</span>
          <Prose className="max-w-none">{decision.answer_text}</Prose>
        </div>
      ) : null}
      <DeliveryNote decision={decision} when={<Ago value={decision.delivered_at} never="-" />} />
      {resumed !== null ? (
        <p className="text-sm text-pretty" data-testid="decision-resumed">
          {t.rich("resumed", {
            run: decision.run_id,
            next: resumed,
            link: (chunks) => (
              <Link href={runHref(decision.project, resumed)} className={cn(LINK, "font-mono")}>
                {chunks}
              </Link>
            ),
          })}
        </p>
      ) : null}
    </section>
  );
}

export function useAnswerForm(
  decision: Decision,
  { onAnswered, onConflict }: { onAnswered?: (decision: Decision) => void; onConflict?: (decision: Decision) => void } = {},
): AnswerFormState {
  const t = useTranslations("inbox.answer");
  const ids = useId();
  const failure = useAnswerFailure();
  const terminalHref = useDecisionTerminalHref(decision);
  const handlers = {
    onAnswered: (answered: Decision) => {
      notify(answerNotice(answered, t, (run) => runHref(answered.project, run)));
      onAnswered?.(answered);
    },
    onFailed: (error: unknown) => notifyFailure(t("failed"), failure(error, decision)),
    onConflict,
  };
  const answer = useAnswerDecision(decision, handlers);
  const credential = useCredentialAnswer(decision, handlers, ids);
  const [option, setOption] = useState<string | null>(() => initialOption(decision) ?? credential.initial);
  const [text, setText] = useState("");
  const [asRule, setAsRule] = useState(false);
  const [problem, setProblem] = useState<AnswerProblem>(null);
  const bytes = utf8Bytes(text.trim());

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (answer.isPending || credential.pending) return;
    const found = answerProblem(option, text, isHubDecision(decision), optionWaits(decision, option));
    setProblem(found);
    // Focus goes where the answer needs work: the first option, or the field (`AnswerFields` gives them these ids).
    if (found === "empty" || found === "option") return document.getElementById(`${ids}-options`)?.querySelector<HTMLInputElement>("input")?.focus();
    if (found === "long" || found === "waits") return document.getElementById(`${ids}-text`)?.focus();
    if (credential.blocks(option, text) || credential.send(option, text)) return;
    answer.mutate(answerBody(option, text, asRule && mayBeRule(decision, option)));
  };

  const onKeyDown = (event: KeyboardEvent<HTMLFormElement>) => {
    if (!isSendShortcut(event.nativeEvent)) return;
    event.preventDefault();
    event.currentTarget.requestSubmit();
  };

  return {
    decision,
    ids,
    option,
    pick: (key: string | null) => {
      setOption(key);
      if (key !== null) setProblem(null);
    },
    text,
    write: (value: string) => {
      setText(value);
      setProblem(null);
    },
    asRule,
    setAsRule,
    problem,
    bytes,
    long: bytes > MAX_ANSWER_BYTES,
    parked: decision.run_state === "parked",
    pending: answer.isPending || credential.pending,
    credential,
    sendLabel: credential.label(option) ?? t("send"),
    terminalHref,
    formProps: {
      onSubmit: submit,
      onKeyDown,
      noValidate: true,
      "aria-label": t("title", { id: decision.id }),
      "aria-busy": answer.isPending || undefined,
      "data-testid": "decision-form",
    },
  };
}

function AnswerForm({
  decision,
  flush,
  onAnswered,
  onConflict,
  onTakeOver,
}: {
  decision: Decision;
  flush: boolean;
  onAnswered?: (decision: Decision) => void;
  onConflict?: (decision: Decision) => void;
  onTakeOver?: () => void;
}) {
  const form = useAnswerForm(decision, { onAnswered, onConflict });
  return <AnswerFormView form={form} flush={flush} onTakeOver={onTakeOver} />;
}

export function DecisionCard({
  decision,
  where,
  headingRef,
  flush = false,
  parksAt: knownParksAt,
  parkedAt,
  inThread = false,
  onAnswered,
  onConflict,
  onTakeOver,
}: {
  decision: Decision;
  where: "inbox" | "run";
  headingRef?: Ref<HTMLHeadingElement>;
  flush?: boolean;
  parksAt?: string | null;
  parkedAt?: string | null;
  onAnswered?: (decision: Decision) => void;
  onConflict?: (decision: Decision) => void;
  onTakeOver?: () => void;
  inThread?: boolean;
}) {
  const ids = useId();
  const { login } = useInboxViewer();
  const access = answerAccess(decision, login);
  const parksAt = useParksAt(decision, knownParksAt);
  const level: HeadingLevel = where === "inbox" ? 2 : 3;
  const open = decision.state === "open";
  // A wait asks nobody anything: its panel says what it waits for instead (web/DESIGN.md, The wait panel).
  if (isWait(decision)) {
    return <WaitCard decision={decision} where={where} headingRef={headingRef} flush={flush} parkedAt={parkedAt ?? null} inThread={inThread} onAnswered={onAnswered} onConflict={onConflict} />;
  }

  return (
    <article
      aria-labelledby={`${ids}-question`}
      className={cn("flex min-w-0 flex-col", flush ? "" : "overflow-hidden rounded-md border bg-card shadow-raised")}
      data-testid="decision"
      data-decision-id={decision.id}
      data-state={decision.state}
    >
      <DecisionHead decision={decision} where={where} access={access} parksAt={parksAt} />
      <div className={cn("flex flex-col gap-3 px-4 pt-4", access === "answer" ? "pb-3" : "pb-4")}>
        <Question level={level} id={`${ids}-question`} headingRef={headingRef} quiet={!open}>
          {decision.question.trim()}
        </Question>
        {open && decision.context ? <FoldedContext text={decision.context} /> : null}
        {open ? <DecisionGrounds decision={decision} /> : null}
        <DecisionFiles decision={decision} />
        {decision.state === "answered" ? <AnswerSummary decision={decision} /> : null}
        <ClosedNote decision={decision} />
        <DecisionChannels decision={decision} />
        {open && access !== "answer" ? (
          <>
            <OptionList decision={decision} />
            {access === "notOwner" || access === "runGone" ? <NoFormNote decision={decision} access={access} /> : null}
          </>
        ) : null}
      </div>
      {access === "answer" ? (
        <AnswerForm key={decision.id} decision={decision} flush={flush} onAnswered={onAnswered} onConflict={onConflict} onTakeOver={onTakeOver} />
      ) : null}
    </article>
  );
}
