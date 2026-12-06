"use client";

import { useTranslations } from "next-intl";

import { type Decision, type HubVia, hubVia } from "./queries";

/** Who answered: the person, the hub for a wait whose time or event came (it has no person), or the hub or the
 * Orchestrator in the person's place. */
export function AnsweredBy({ decision }: { decision: Decision }) {
  const t = useTranslations("inbox.decision");
  if (decision.answered_by === null && decision.category === "wait") return <span data-testid="decision-woke">{t("woke")}</span>;
  const via = hubVia(decision);
  if (decision.answered_by === null && via !== null) {
    return <span data-testid="decision-by-hub">{via === "orchestrator" ? t("byOrchestrator") : t("byHub")}</span>;
  }
  return t.rich("answeredBy", {
    login: decision.answered_by ?? decision.owner,
    who: (chunks) => <span className="font-mono text-foreground">{chunks}</span>,
  });
}

/** A channel's kind as a person reads it: telegram is Telegram. */
function channelName(kind: string): string {
  return kind.charAt(0).toUpperCase() + kind.slice(1);
}

/** The source of an answer given in the person's place, in words. */
function hubWords(t: ReturnType<typeof useTranslations<"inbox.decision">>, via: HubVia, decision: Decision): string {
  if (via === "rule") return t("viaRule", { rule: decision.rule_id ?? 0 });
  if (via === "precedent") return t("viaPrecedent", { id: decision.precedent_id ?? 0 });
  if (via === "orchestrator") return t("viaOrchestrator");
  return t("viaAutopilot");
}

/**
 * How an answer came: words with no option from a person are a free answer, and an answer through a
 * channel of a core plugin names it (`answered_via`, null from the web or the CLI). Nothing for an option on the web.
 */
export function AnswerVia({ decision }: { decision: Decision }) {
  const t = useTranslations("inbox.decision");
  const hub = hubVia(decision);
  if (decision.reversed_at || hub !== null) {
    const words = decision.reversed_at || hub === null ? t("reversed") : hubWords(t, hub, decision);
    return (
      <p className="text-sm text-pretty" data-testid="decision-answer-via" data-via={decision.answered_via ?? undefined}>
        {words}
      </p>
    );
  }
  const via = decision.answered_via ? channelName(decision.answered_via) : null;
  const free = decision.answer_option === null && Boolean(decision.answer_text) && decision.answered_by !== null;
  if (!free && via === null) return null;
  const words = free ? (via !== null ? t("freeAnswerVia", { channel: via }) : t("freeAnswer")) : t("answeredVia", { channel: via ?? "" });
  return (
    <p className="text-sm text-pretty" data-testid="decision-answer-via" data-free={free ? "true" : undefined}>
      {words}
    </p>
  );
}
