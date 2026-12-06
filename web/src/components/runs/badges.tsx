"use client";

import { FilePen, MessagesSquare, Puzzle, Workflow } from "lucide-react";
import { useTranslations } from "next-intl";

import { Tag } from "@/components/data/identifier";

export function PlanRunKindBadge({ className }: { className?: string }) {
  const t = useTranslations("runs.planRun");
  return (
    <Tag className={className} data-testid="run-kind" data-kind="plan">
      <Workflow aria-hidden="true" />
      {t("kind")}
    </Tag>
  );
}

export function AuthorRunKindBadge({ className }: { className?: string }) {
  const t = useTranslations("runs.author");
  return (
    <Tag className={className} data-testid="run-kind" data-kind="author">
      <FilePen aria-hidden="true" />
      {t("kind")}
    </Tag>
  );
}

export function ChatRunKindBadge({ className }: { className?: string }) {
  const t = useTranslations("runs.chatRun");
  return (
    <Tag className={className} data-testid="run-kind" data-kind="chat">
      <MessagesSquare aria-hidden="true" />
      {t("kind")}
    </Tag>
  );
}

export function TaskRunKindBadge({ className }: { className?: string }) {
  const t = useTranslations("runs.taskRun");
  return (
    <Tag className={className} data-testid="run-kind" data-kind="task">
      <Puzzle aria-hidden="true" />
      {t("kind")}
    </Tag>
  );
}
