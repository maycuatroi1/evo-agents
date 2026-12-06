"use client";

import { useMutation, useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronRight, Undo2 } from "lucide-react";
import type { Route } from "next";
import Link from "next/link";
import { useTranslations } from "next-intl";
import type { MouseEvent } from "react";

import { Ago } from "@/components/data/ago";
import { notify, notifyFailure } from "@/components/feedback/toast";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { browserApi } from "@/lib/api/browser";
import { projectsQuery, queryKeys } from "@/lib/queries";
import { cn } from "@/lib/utils";

import { useAnswerFailure, useInboxViewer } from "./hooks";
import { answeredDecisionsQuery, type Decision, decisionKeys, hubAnswered, hubVia, inboxKeys, reverseDecision } from "./queries";

/**
 * The Inbox's group of what was answered in the visitor's place (autopilot after the wait, a rule of the project, the
 * answer a person gave the same question, or the Orchestrator that did the step with their rights): the answered decisions asked of them whose answer they have not reversed. A row opens the decision in the
 * Inbox's sheet, where its source shows; Undo offers the other options and sends the one chosen as the reversal.
 */
export function InboxHubAnswered({ href, selected, onOpen }: { href: (id: number) => Route; selected: number | null; onOpen: (id: number) => void }) {
  const t = useTranslations("inbox.hubAnswered");
  const { login } = useInboxViewer();
  const projects = useQuery(projectsQuery(browserApi));
  const answered = useQueries({
    queries: (projects.data ?? []).map((project) => answeredDecisionsQuery(browserApi, project.name)),
  });
  const decisions = answered
    .flatMap((read) => read.data?.decisions ?? [])
    .filter((decision) => hubAnswered(decision) && login !== null && (decision.asked_of ?? decision.owner) === login)
    .sort((a, b) => Date.parse(b.answered_at ?? "") - Date.parse(a.answered_at ?? ""));
  if (decisions.length === 0) return null;
  const follow = (id: number) => (event: MouseEvent<HTMLAnchorElement>) => {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    onOpen(id);
  };
  return (
    <section aria-labelledby="inbox-hub-answered-title" className="flex flex-col gap-2.5" data-testid="inbox-hub-answered">
      <h2 id="inbox-hub-answered-title" className="flex items-center gap-2 text-sm font-medium text-muted-foreground">
        {t("title")}
        <span className="rounded-full bg-muted px-1.5 text-xs text-muted-foreground tabular-nums" aria-hidden="true">
          {decisions.length}
        </span>
        <span className="sr-only">{` (${t("count", { count: decisions.length })})`}</span>
      </h2>
      <ul className="flex flex-col gap-2">
        {decisions.map((decision) => (
          <HubAnsweredRow key={decision.id} decision={decision} href={href(decision.id)} selected={selected === decision.id} onClick={follow(decision.id)} />
        ))}
      </ul>
    </section>
  );
}

/** Reverse one answer of the hub with the option chosen instead: the decision is the one the hub returned. */
function useUndo(decision: Decision) {
  const t = useTranslations("inbox.hubAnswered");
  const failure = useAnswerFailure();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (option: string) => reverseDecision(browserApi(), decision.project, decision.id, { option }),
    onSuccess: (reversed) => {
      queryClient.setQueryData(decisionKeys(decision.project).one(decision.id), reversed);
      notify({ tone: "success", text: t("undoneTitle"), description: t("undoneText", { id: decision.id }) });
    },
    onError: (error) => notifyFailure(t("undoFailed"), failure(error, decision)),
    onSettled: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: decisionKeys(decision.project).all }),
        queryClient.invalidateQueries({ queryKey: inboxKeys.all }),
        queryClient.invalidateQueries({ queryKey: queryKeys.overview }),
      ]),
  });
}

/** Where the answer came from: the autopilot, rule #N, decision #N a person answered, or the Orchestrator. */
function HubSource({ decision }: { decision: Decision }) {
  const t = useTranslations("inbox.hubAnswered");
  const via = hubVia(decision);
  if (via === "rule") return t("rule", { rule: decision.rule_id ?? 0 });
  if (via === "precedent") return t("precedent", { id: decision.precedent_id ?? 0 });
  if (via === "orchestrator") return t("orchestrator");
  return t("autopilot");
}

function HubAnsweredRow({ decision, href, selected, onClick }: { decision: Decision; href: Route; selected: boolean; onClick: (event: MouseEvent<HTMLAnchorElement>) => void }) {
  const t = useTranslations("inbox.hubAnswered");
  const undo = useUndo(decision);
  const chosen = decision.options.find((option) => option.key === decision.answer_option) ?? null;
  const others = decision.options.filter((option) => option.key !== decision.answer_option && option.waits !== true);
  return (
    <li className="flex min-w-0 items-stretch gap-2" data-testid="inbox-hub-answer" data-decision-id={decision.id} data-via={decision.answered_via ?? undefined}>
      <Link
        href={href}
        onClick={onClick}
        className={cn(
          "flex min-h-11 min-w-0 flex-1 items-center gap-3 rounded-md border bg-card px-3.5 py-2.5 transition-colors hover:bg-accent sm:px-4",
          selected && "border-brand/50 bg-surface-selected ring-1 ring-brand/30",
        )}
        aria-current={selected ? "true" : undefined}
        data-decision-link={decision.id}
      >
        <span className="flex min-w-0 flex-1 flex-col gap-1">
          <span className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-[13px]">
            <span className="font-medium tabular-nums">{t("run", { run: decision.run_id })}</span>
            <span className="rounded-full bg-muted px-2 py-0.5 text-xs text-muted-foreground" data-testid="inbox-hub-answer-source">
              <HubSource decision={decision} />
            </span>
          </span>
          <span className="line-clamp-2 text-[13px] leading-[18px] text-muted-foreground [overflow-wrap:anywhere]">{decision.question}</span>
          <span className="text-xs text-muted-foreground">
            {chosen ? t("chose", { option: chosen.label }) : t("chosePlain")}
            {", "}
            <span className="font-mono">{decision.project}</span>
            {", "}
            {t.rich("answered", { time: () => <Ago value={decision.answered_at} never="-" /> })}
          </span>
        </span>
        <ChevronRight className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
      </Link>
      <DropdownMenu modal={false}>
        <DropdownMenuTrigger asChild>
          <Button type="button" variant="outline" className="h-auto self-center" busy={undo.isPending} disabled={others.length === 0} data-testid="inbox-hub-undo">
            <Undo2 aria-hidden="true" />
            {t("undo")}
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="min-w-48" aria-label={t("undoMenu")}>
          {others.map((option) => (
            <DropdownMenuItem key={option.key} onSelect={() => undo.mutate(option.key)} data-testid="inbox-hub-undo-option" data-key={option.key}>
              {option.label}
            </DropdownMenuItem>
          ))}
        </DropdownMenuContent>
      </DropdownMenu>
    </li>
  );
}
