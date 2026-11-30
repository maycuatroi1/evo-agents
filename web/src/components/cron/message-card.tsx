"use client";

import { useQuery } from "@tanstack/react-query";
import { AlarmClock, CircleCheck, CirclePause, CirclePlay, CircleX, PencilLine, Plus, TimerOff, Trash2, X } from "lucide-react";
import Link from "next/link";
import { useFormatter, useTranslations } from "next-intl";
import { useId, useState } from "react";

import { notify, notifyFailure } from "@/components/feedback/toast";
import type { CronMessageCardProps } from "@/components/message-cards";
import { type StatusLook, StatusPill } from "@/components/status/status-badge";
import { Button } from "@/components/ui/button";
import { browserApi } from "@/lib/api/browser";

import { useCronWrite } from "./hooks";
import { DeleteDialog, PauseDialog, useQuickActions } from "./job-actions";
import { CronJobDialog } from "./job-dialog";
import { type CronForm, emptyForm } from "./model";
import { PausedBadge, Relative, useScheduleText } from "./parts";
import { acceptCronOffer, type CronCard, cronJobsHref, cronJobsQuery, dismissCronOffer } from "./queries";

const STATE_LOOKS: Record<"created" | "dismissed" | "expired", StatusLook> = {
  created: { tone: "success", icon: CircleCheck },
  dismissed: { tone: "neutral", icon: CircleX },
  expired: { tone: "neutral", icon: TimerOff },
};

/** The job dialog's form for an offer: its name, schedule, agent and prompt, the job's threads in this chat. */
function offerForm(card: CronCard, chatId: number): CronForm {
  return { ...emptyForm(card.timezone), name: card.name, cron: card.cron, agent: card.agent ?? "", chat: String(chatId), prompt: card.prompt };
}

/** The schedule in words, its expression and zone, and its next fires in the visitor's own time zone. */
function Schedule({ card }: { card: CronCard }) {
  const t = useTranslations("cron.card");
  const text = useScheduleText();
  const format = useFormatter();
  return (
    <div className="flex min-w-0 flex-col gap-1 text-[13px] leading-[18px]">
      <p className="text-foreground" data-testid="cron-card-schedule">
        {text(card.cron)}{" "}
        <span className="text-fg-subtle">
          (<span className="font-mono">{card.cron}</span>, {card.timezone})
        </span>
      </p>
      {card.next_fires.length > 0 ? (
        <p className="text-muted-foreground">
          {t("next")}{" "}
          <span className="tabular-nums" data-testid="cron-card-next">
            {format.list(
              card.next_fires.map((value) => format.dateTime(new Date(value), { dateStyle: "medium", timeStyle: "short" })),
              { type: "conjunction" },
            )}
          </span>
        </p>
      ) : null}
    </div>
  );
}

/** Pause or Resume, Edit and Delete of the job a card links, for who manages it; the job is read from the project. */
function JobButtons({ card }: { card: CronCard }) {
  const t = useTranslations("cron.actions");
  const jobs = useQuery({ ...cronJobsQuery(browserApi, card.project), enabled: card.job && card.can_manage });
  const job = jobs.data?.find((item) => item.name === card.name) ?? null;
  const quick = useQuickActions(card.project);
  const [open, setOpen] = useState<"pause" | "edit" | "delete" | null>(null);
  if (job === null) return null;
  return (
    <div className="flex flex-wrap gap-1.5">
      {job.paused ? (
        <Button type="button" variant="outline" size="sm" onClick={() => quick.resume(job)} data-testid="cron-card-resume">
          <CirclePlay aria-hidden="true" />
          {t("resume")}
        </Button>
      ) : (
        <Button type="button" variant="outline" size="sm" onClick={() => setOpen("pause")} data-testid="cron-card-pause">
          <CirclePause aria-hidden="true" />
          {t("pause")}
        </Button>
      )}
      {job.can_change ? (
        <Button type="button" variant="outline" size="sm" onClick={() => setOpen("edit")} data-testid="cron-card-edit">
          <PencilLine aria-hidden="true" />
          {t("edit")}
        </Button>
      ) : null}
      <Button type="button" variant="quiet-danger" size="sm" onClick={() => setOpen("delete")} data-testid="cron-card-delete">
        <Trash2 aria-hidden="true" />
        {t("delete")}
      </Button>
      {open === "pause" ? <PauseDialog project={card.project} job={job} onClose={() => setOpen(null)} /> : null}
      {open === "delete" ? <DeleteDialog project={card.project} job={job} onClose={() => setOpen(null)} /> : null}
      <CronJobDialog project={card.project} job={job} open={open === "edit"} onOpenChange={(next) => setOpen(next ? "edit" : null)} />
    </div>
  );
}

/** Create, Edit (the job dialog, prefilled) and Dismiss of an open offer, for a writer of the project. */
function OfferButtons({ card, chatId }: { card: CronCard; chatId: number }) {
  const t = useTranslations("cron.card");
  const { busy, run } = useCronWrite<CronCard>(card.project);
  const [editing, setEditing] = useState(false);
  const failed = (title: string) => (failure: Awaited<ReturnType<typeof run>>) => {
    if (failure) notifyFailure(title, failure);
  };
  const create = () =>
    void run(
      () => acceptCronOffer(browserApi(), chatId, card.offer_id),
      () => notify({ tone: "success", text: t("createdToast", { name: card.name }) }),
      { 403: t("forbidden"), 404: t("closed"), 409: t("taken", { name: card.name }), 422: t("refused") },
    ).then(failed(t("createFailed")));
  const dismiss = (job: string | null) =>
    void run(
      () => dismissCronOffer(browserApi(), chatId, card.offer_id, job),
      () => undefined,
      { 403: t("forbidden"), 404: t("closed") },
    ).then(failed(t("dismissFailed")));
  return (
    <div className="flex flex-wrap gap-1.5">
      <Button type="button" size="sm" busy={busy} onClick={create} data-testid="cron-card-create">
        <Plus aria-hidden="true" />
        {t("create")}
      </Button>
      <Button type="button" variant="outline" size="sm" disabled={busy} onClick={() => setEditing(true)} data-testid="cron-card-edit">
        <PencilLine aria-hidden="true" />
        {t("edit")}
      </Button>
      <Button type="button" variant="ghost" size="sm" disabled={busy} onClick={() => dismiss(null)} data-testid="cron-card-dismiss">
        <X aria-hidden="true" />
        {t("dismiss")}
      </Button>
      <CronJobDialog project={card.project} job={null} initial={offerForm(card, chatId)} open={editing} onOpenChange={setEditing} onCreated={(name) => dismiss(name)} />
    </div>
  );
}

/**
 * The card of a cron job an agent set up in a chat thread (docs/hub.md, Cron jobs), on the hub's message there.
 * Created: the job the agent made, under its owner's name, with its schedule, its next three fires in the visitor's
 * time zone, and Pause, Edit and Delete for who manages it. Proposed: what the agent offered, its prompt as written and
 * that it runs as who presses Create; a writer creates it, edits it first in the job dialog, or dismisses it. An offer
 * makes one job and closes; it expires after 7 days. A `message_changed` event redraws the card after each of these.
 */
export function CronMessageCard({ chatId, card }: CronMessageCardProps) {
  const t = useTranslations("cron.card");
  const id = useId();
  const proposed = card.state === "open";
  const madeHere = card.state === "created";
  return (
    <section
      aria-labelledby={`${id}-title`}
      className="flex w-full max-w-[46rem] min-w-0 flex-col gap-2 rounded-md border bg-card px-3 py-2.5 shadow-raised"
      data-testid="cron-message-card"
      data-state={card.state}
    >
      <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
        <AlarmClock className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
        <h3 id={`${id}-title`} className="min-w-[8rem] flex-1 text-sm font-semibold [overflow-wrap:anywhere]">
          {madeHere ? t("createdTitle") : t("proposedTitle")}
          <span className="ml-1.5 font-mono font-normal">{card.name}</span>
        </h3>
        {card.paused && card.job ? <PausedBadge /> : null}
        {card.state !== "open" ? <StatusPill look={STATE_LOOKS[card.state]} label={t(`state.${card.state}`)} data-testid="cron-card-state" /> : null}
      </div>
      <Schedule card={card} />
      <p className="text-[13px] leading-[18px] text-muted-foreground [overflow-wrap:anywhere]">
        {card.agent ? t("agent", { agent: card.agent }) : null} {proposed ? <strong className="font-medium text-foreground">{t("runsAsYou")}</strong> : card.owner ? t("runsAs", { owner: card.owner }) : null}
      </p>
      {proposed ? (
        <pre className="max-h-48 overflow-auto rounded-sm bg-muted px-2.5 py-2 font-sans text-[13px] leading-[18px] whitespace-pre-wrap [overflow-wrap:anywhere]" aria-label={t("prompt")} data-testid="cron-card-prompt">
          {card.prompt}
        </pre>
      ) : null}
      {proposed ? (
        <p className="text-xs text-fg-subtle">
          {t("expires")} <Relative value={card.expires_at} />
        </p>
      ) : card.decided_by && card.state !== "expired" ? (
        <p className="text-xs text-fg-subtle">{t(card.state === "dismissed" ? "dismissedBy" : "decidedBy", { who: card.decided_by })}</p>
      ) : null}
      {madeHere && !card.job ? <p className="text-xs text-fg-subtle">{t("deleted")}</p> : null}
      {proposed && card.can_create ? <OfferButtons card={card} chatId={chatId} /> : null}
      {madeHere && card.job && card.can_manage ? <JobButtons card={card} /> : null}
      {madeHere && card.job ? (
        <Link href={cronJobsHref(card.project)} className="w-fit text-xs text-muted-foreground underline-offset-4 hover:text-foreground hover:underline">
          {t("open")}
        </Link>
      ) : null}
    </section>
  );
}
