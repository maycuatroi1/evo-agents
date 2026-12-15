"use client";

import { useQuery } from "@tanstack/react-query";
import { Bell, CheckCheck, Inbox, Lightbulb, MessageCircleQuestionMark, SearchX, Signpost } from "lucide-react";
import type { Route } from "next";
import { usePathname, useSearchParams } from "next/navigation";
import { useTimeZone, useTranslations } from "next-intl";
import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";

import { notify, notifyFailure } from "@/components/feedback/toast";
import { Pager } from "@/components/admin/pager";
import { usePagedQuery } from "@/components/admin/use-paged-query";
import { PageHeader } from "@/components/shell/page-header";
import { QueryView } from "@/components/states/query-view";
import { EmptyState, TableSkeleton } from "@/components/states/states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { browserApi } from "@/lib/api/browser";
import type { ApiErrorInfo } from "@/lib/api/errors";

import { DecisionSheet } from "./decision-sheet";
import { useInboxViewer, useMarkRead, useMarkUnread, useReadFailure } from "./hooks";
import {
  groupInbox,
  type InboxEntry,
  type InboxFilters,
  inboxQuery,
  inboxSearch,
  isFiltered,
  NO_FILTERS,
  notificationOfDecision,
  notificationOfProposal,
  readInboxFilters,
  splitInbox,
  unreadIds,
} from "./model";
import { NotificationItem } from "./notification-item";
import { InboxDays, NotificationRow, RunGroup } from "./notification-row";
import { InboxToolbar } from "./inbox-toolbar";
import { InboxHubAnswered } from "./inbox-hub-answered";
import { InboxWaits } from "./inbox-waits";
import { useRowKeys } from "./row-keys";
import { ProposalSheet } from "./proposal-sheet";
import { NoticeSettingsButton } from "./notice-settings";
import { TelegramButton } from "./telegram-dialog";
import {
  MAX_READ_IDS,
  type Notification,
  type NotificationList,
  notificationCountQuery,
  notificationsQuery,
} from "./queries";

function useInboxUrl() {
  const params = useSearchParams();
  const pathname = usePathname();
  const filters = readInboxFilters(params);
  const href = useCallback((next: InboxFilters) => `${pathname}${inboxSearch(next)}` as Route, [pathname]);
  const replace = (next: InboxFilters) => window.history.replaceState(null, "", href(next));
  const push = (next: InboxFilters) => window.history.pushState(null, "", href(next));
  return { filters, href, replace, push };
}

function ListSection({
  title,
  count,
  testId,
  list = true,
  children,
}: {
  title: string;
  count: number;
  testId: string;
  list?: boolean;
  children: ReactNode;
}) {
  const t = useTranslations("inbox");
  const id = `${testId}-title`;
  return (
    <section aria-labelledby={id} className="flex flex-col gap-2.5" data-testid={testId}>
      <h2 id={id} className="flex items-center gap-2 text-sm font-medium text-muted-foreground">
        {title}
        <span className="rounded-full bg-muted px-1.5 text-xs text-muted-foreground tabular-nums" aria-hidden="true">
          {count}
        </span>
        <span className="sr-only">{` (${t("count", { count })})`}</span>
      </h2>
      {list ? <ul className="flex flex-col gap-2.5">{children}</ul> : children}
    </section>
  );
}

type ReadMarker = number | "all" | `run:${string}`;

export function InboxPage({
  initialError,
  projectPanels,
}: {
  initialError: ApiErrorInfo | null;
  projectPanels?: (project: string) => ReactNode;
}) {
  const t = useTranslations("inbox");
  const { filters, href, replace, push } = useInboxUrl();
  const viewer = useInboxViewer();
  const { state, stale } = usePagedQuery(notificationsQuery(browserApi, inboxQuery(filters)), initialError, { live: true });
  const count = useQuery(notificationCountQuery(browserApi));
  const markRead = useMarkRead();
  const markUnread = useMarkUnread();
  const readFailure = useReadFailure();
  const [reading, setReading] = useState<ReadMarker | null>(null);
  const list: NotificationList | null = state.status === "success" ? state.data : null;
  const selected = filters.decision;
  const selectedNotification = selected !== null && list ? notificationOfDecision(list.notifications, selected) : null;
  const selectedProposal = filters.proposal;
  const proposalNotification = selectedProposal !== null && list ? notificationOfProposal(list.notifications, selectedProposal) : null;

  const read = (target: { ids: number[] } | { all: true }, marker: ReadMarker) => {
    setReading(marker);
    markRead.mutate(target, {
      onSettled: () => setReading(null),
      onSuccess: (result) =>
        void notify({ tone: "success", text: typeof marker === "number" ? t("markedOne") : t("markedAll", { count: result.read }) }),
      onError: (error) => void notifyFailure(t("markFailed"), readFailure(error)),
    });
  };

  const unread = (id: number) => {
    setReading(id);
    markUnread.mutate([id], {
      onSettled: () => setReading(null),
      onSuccess: () => void notify({ tone: "success", text: t("markedUnread") }),
      onError: (error) => void notifyFailure(t("markUnreadFailed"), readFailure(error)),
    });
  };

  // Opening a decision or a proposal reads its notification, as answering it would; once per notification and visit.
  const marked = useRef(new Set<number>());
  const { mutate: markOne } = markRead;
  const opened = selectedNotification ?? proposalNotification;
  const openUnread = opened && opened.read_at === null ? opened.id : null;
  useEffect(() => {
    if (openUnread === null || marked.current.has(openUnread)) return;
    marked.current.add(openUnread);
    markOne({ ids: [openUnread] });
  }, [openUnread, markOne]);

  const openDecision = (id: number) => push({ ...filters, decision: id, proposal: null });
  // Closing pushes the list's URL, so Back opens the decision again, as Back from it closed it.
  const closeDecision = () => push({ ...filters, decision: null });
  const openProposal = (id: number) => push({ ...filters, proposal: id, decision: null });
  const closeProposal = () => push({ ...filters, proposal: null });
  const setFilters = (next: InboxFilters) => replace(next);

  const counts = count.data;
  const filtered = isFiltered(filters);
  const pageUnread = list ? unreadIds(list.notifications, MAX_READ_IDS) : [];
  const nothingToRead = filtered ? pageUnread.length === 0 : (counts?.unread ?? 0) === 0;
  const projects = viewer.projects;
  useRowKeys();

  return (
    <>
      <PageHeader
        title={t("title")}
        tags={
          counts ? (
            <>
              <Badge variant={counts.unread > 0 ? "info" : "secondary"} data-testid="inbox-unread-count" data-count={counts.unread}>
                <Bell aria-hidden="true" />
                {t("unreadCount", { count: counts.unread })}
              </Badge>
              {counts.open_decisions > 0 ? (
                <Badge variant="warning" data-testid="inbox-open-count" data-count={counts.open_decisions}>
                  <MessageCircleQuestionMark aria-hidden="true" />
                  {t("openCount", { count: counts.open_decisions })}
                </Badge>
              ) : null}
              {(counts.open_proposals ?? 0) > 0 ? (
                <Badge variant="warning" data-testid="inbox-open-proposals" data-count={counts.open_proposals}>
                  <Lightbulb aria-hidden="true" />
                  {t("openProposals", { count: counts.open_proposals })}
                </Badge>
              ) : null}
              {(counts.open_items ?? 0) > 0 ? (
                <Badge variant="warning" data-testid="inbox-open-items" data-count={counts.open_items}>
                  <Signpost aria-hidden="true" />
                  {t("openItems", { count: counts.open_items })}
                </Badge>
              ) : null}
            </>
          ) : null
        }
        actions={
          <>
            <TelegramButton />
            <NoticeSettingsButton />
            <Button
              type="button"
              variant="outline"
              className="aria-disabled:cursor-not-allowed aria-disabled:opacity-50"
              aria-disabled={nothingToRead || reading !== null || undefined}
              busy={reading === "all"}
              onClick={() => {
                if (nothingToRead || reading !== null) return;
                if (filtered) read({ ids: pageUnread }, "all");
                else read({ all: true }, "all");
              }}
              data-testid="inbox-mark-all"
            >
              <CheckCheck aria-hidden="true" />
              {filtered ? t("markShown") : t("markAll")}
            </Button>
          </>
        }
      />
      <div className="flex flex-col gap-6">
        <section aria-labelledby="inbox-list-title" className="flex min-w-0 flex-col gap-4" data-testid="inbox-list">
          <h2 id="inbox-list-title" className="sr-only">
            {t("listTitle")}
          </h2>
          <InboxToolbar filters={filters} projects={projects} onChange={setFilters} />
          <QueryView state={state} loading={<TableSkeleton rows={4} />}>
            {(page) => (
              <InboxList
                needsYou={counts ? counts.needs_you : null}
                page={page}
                filters={filters}
                stale={stale}
                selected={selected}
                selectedProposal={selectedProposal}
                reading={reading}
                onReadMany={(ids, marker) => read({ ids }, marker)}
                onOnlyRun={(run) => setFilters({ ...filters, run, page: 1 })}
                decisionHref={(id) => href({ ...filters, decision: id, proposal: null })}
                proposalHref={(id) => href({ ...filters, proposal: id, decision: null })}
                onOpenDecision={openDecision}
                onOpenProposal={openProposal}
                onRead={(id) => read({ ids: [id] }, id)}
                onUnread={unread}
                onClear={() => setFilters({ ...NO_FILTERS, decision: filters.decision, proposal: filters.proposal })}
                onPage={(next) => setFilters({ ...filters, page: next })}
              />
            )}
          </QueryView>
        </section>
        {filters.project && projectPanels ? projectPanels(filters.project) : null}
      </div>
      <DecisionSheet
        target={selected !== null ? { id: selected, project: selectedNotification?.project ?? null } : null}
        onClose={closeDecision}
        screen
        returnFocus={(id) => document.querySelector<HTMLElement>(`[data-decision-link="${id}"]`)}
      />
      <ProposalSheet
        target={selectedProposal !== null ? { id: selectedProposal, project: proposalNotification?.project ?? null } : null}
        onClose={closeProposal}
        returnFocus={(id) => document.querySelector<HTMLElement>(`[data-proposal-link="${id}"]`)}
      />
    </>
  );
}

export function InboxList({
  page,
  needsYou,
  filters,
  stale,
  selected,
  selectedProposal,
  reading,
  onReadMany,
  onOnlyRun,
  decisionHref,
  proposalHref,
  onOpenDecision,
  onOpenProposal,
  onRead,
  onUnread,
  onClear,
  onPage,
}: {
  page: NotificationList;
  needsYou: number | null;
  filters: InboxFilters;
  stale: boolean;
  selected: number | null;
  selectedProposal: number | null;
  reading: ReadMarker | null;
  onReadMany: (ids: number[], marker: ReadMarker) => void;
  onOnlyRun: (run: number) => void;
  decisionHref: (id: number) => Route;
  proposalHref: (id: number) => Route;
  onOpenDecision: (id: number) => void;
  onOpenProposal: (id: number) => void;
  onRead: (id: number) => void;
  onUnread: (id: number) => void;
  onClear: () => void;
  onPage: (page: number) => void;
}) {
  const t = useTranslations("inbox");
  const timeZone = useTimeZone() ?? "UTC";
  const { waiting, rest, reports } = splitInbox(page.notifications);
  const days = groupInbox(rest, timeZone);
  const reportDays = groupInbox(reports, timeZone);
  const filtered = isFiltered(filters);
  const waitingTotal = filtered || needsYou === null ? waiting.length : Math.max(needsYou, waiting.length);
  const props = (notification: Notification) => ({
    notification,
    href:
      notification.kind === "proposal" && notification.proposal_id != null
        ? proposalHref(notification.proposal_id)
        : notification.decision_id !== null
          ? decisionHref(notification.decision_id)
          : null,
    selected:
      (notification.kind === "decision" && notification.decision_id === selected) ||
      (notification.kind === "proposal" && notification.proposal_id === selectedProposal),
    onOpenDecision,
    onOpenProposal,
    onRead,
    reading: reading === notification.id || reading === "all",
  });
  const item = (notification: Notification) => <NotificationItem key={notification.id} {...props(notification)} />;
  const row = (notification: Notification, nested = false) => <NotificationRow key={notification.id} {...props(notification)} onUnread={onUnread} nested={nested} />;
  const entry = (one: InboxEntry) =>
    one.type === "single" ? (
      row(one.notification)
    ) : (
      <RunGroup
        key={one.key}
        entry={one}
        row={(notification) => row(notification, true)}
        onReadMany={(ids) => onReadMany(ids, `run:${one.key}`)}
        onOnlyRun={onOnlyRun}
        reading={reading === `run:${one.key}` || reading === "all"}
      />
    );
  return (
    <div className="flex flex-col gap-4" aria-busy={stale || undefined}>
      <p aria-live="polite" className="text-sm text-muted-foreground" data-testid="inbox-summary">
        {filtered ? t("summary.filtered", { count: page.total }) : t("summary.all", { count: page.total })}
      </p>
      {page.notifications.length === 0 ? (
        filtered || filters.page > 1 ? (
          <EmptyState icon={SearchX} title={t("noResults.title")} description={t("noResults.description")}>
            <Button variant="outline" onClick={onClear} data-testid="inbox-clear-filters">
              {t("noResults.clear")}
            </Button>
          </EmptyState>
        ) : (
          <>
            <InboxWaits href={decisionHref} selected={selected} onOpen={onOpenDecision} />
            <InboxHubAnswered href={decisionHref} selected={selected} onOpen={onOpenDecision} />
            <EmptyState icon={Inbox} title={t("empty.title")} />
          </>
        )
      ) : (
        <>
          {waiting.length > 0 ? (
            <ListSection title={t("waitingTitle")} count={waitingTotal} testId="inbox-waiting">
              {waiting.map(item)}
              {waitingTotal > waiting.length ? (
                <li className="text-xs text-muted-foreground" data-testid="inbox-waiting-more">
                  {t("waitingMore", { shown: waiting.length, total: waitingTotal })}
                </li>
              ) : null}
            </ListSection>
          ) : null}
          {filtered ? null : <InboxWaits href={decisionHref} selected={selected} onOpen={onOpenDecision} />}
          {filtered ? null : <InboxHubAnswered href={decisionHref} selected={selected} onOpen={onOpenDecision} />}
          {rest.length > 0 ? (
            <ListSection title={waiting.length > 0 ? t("restTitle") : t("allTitle")} count={rest.length} testId="inbox-rest" list={false}>
              <InboxDays days={days} entry={entry} />
            </ListSection>
          ) : null}
          {reports.length > 0 ? (
            <ListSection title={t("reportsTitle")} count={reports.length} testId="inbox-reports" list={false}>
              <InboxDays days={reportDays} entry={entry} idPrefix="inbox-report-day" />
            </ListSection>
          ) : null}
        </>
      )}
      <Pager
        label={t("pagerLabel")}
        page={filters.page}
        count={page.notifications.length}
        hasNext={page.offset + page.limit < page.total}
        canGoBack={filters.page > 1}
        atStart={filters.page === 1}
        busy={stale}
        onNext={() => onPage(filters.page + 1)}
        onPrevious={() => onPage(Math.max(1, filters.page - 1))}
        onFirst={() => onPage(1)}
      />
    </div>
  );
}

