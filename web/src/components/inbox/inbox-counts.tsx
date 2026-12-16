"use client";

import { Bell, Lightbulb, type LucideIcon, MessageCircleQuestionMark, Signpost } from "lucide-react";
import type { Route } from "next";
import Link from "next/link";
import { useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";

import { inboxSearch, NO_FILTERS } from "./model";
import type { InboxKind, NotificationCount } from "./queries";

export function inboxKindHref(kind: InboxKind): Route {
  return `/inbox${inboxSearch({ ...NO_FILTERS, kind })}` as Route;
}

type Waiting = { kind: InboxKind; value: number; message: "openCount" | "openProposals" | "openItems"; icon: LucideIcon; testId: string };

export function InboxCounts({ counts }: { counts: NotificationCount }) {
  const t = useTranslations("inbox");
  const waiting: Waiting[] = [
    { kind: "decision", value: counts.open_decisions, message: "openCount", icon: MessageCircleQuestionMark, testId: "inbox-open-count" },
    { kind: "proposal", value: counts.open_proposals ?? 0, message: "openProposals", icon: Lightbulb, testId: "inbox-open-proposals" },
    { kind: "item", value: counts.open_items ?? 0, message: "openItems", icon: Signpost, testId: "inbox-open-items" },
  ];
  return (
    <>
      <Badge variant={counts.unread > 0 ? "info" : "secondary"} data-testid="inbox-unread-count" data-count={counts.unread}>
        <Bell aria-hidden="true" />
        {t("unreadCount", { count: counts.unread })}
      </Badge>
      {waiting
        .filter(({ value }) => value > 0)
        .map(({ kind, value, message, icon: Icon, testId }) => (
          <Badge key={kind} asChild variant="warning" className="hover:underline" data-testid={testId} data-count={value}>
            <Link href={inboxKindHref(kind)}>
              <Icon aria-hidden="true" />
              {t(message, { count: value })}
            </Link>
          </Badge>
        ))}
    </>
  );
}
