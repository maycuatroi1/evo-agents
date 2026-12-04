"use client";

import { CircleAlert, CircleX, GitPullRequestArrow, UserRound } from "lucide-react";
import { useTranslations } from "next-intl";
import type { ReactNode } from "react";

import { Identifier } from "@/components/data/identifier";
import { useHubQuery } from "@/components/states/query-view";
import { browserApi } from "@/lib/api/browser";
import { LOOP_REFRESH_MS, loopQuery, type LoopItemChain } from "@/lib/loop-queries";

type Wait = { key: string; icon: typeof CircleAlert; tone: string; text: string };

const text = (value: unknown): string | null => (typeof value === "string" && value ? value : null);
const ids = (value: unknown): string => (Array.isArray(value) ? value.filter((id): id is string => typeof id === "string").join(", ") : "");

/**
 * What a use case in `delivering` waits on, one line each, as the hub says it (`waiting_on`: the release branch of a
 * repo its change is not in yet, with the pull request; the criteria that failed; the ones not checked, and those a
 * member must still sign). A use case that waits on nothing shows nothing.
 */
export function useWaits() {
  const t = useTranslations("loop.waitingOn");
  return (waits: readonly Record<string, unknown>[] | undefined): Wait[] =>
    (waits ?? []).flatMap((wait, index): Wait[] => {
      if (wait.on === "release_branch") {
        const repo = text(wait.repo) ?? "";
        const branch = text(wait.branch);
        const pr = typeof wait.pr === "number" ? wait.pr : null;
        const words = !branch ? t("releaseUnread", { repo }) : pr === null ? t("release", { branch, repo }) : t("releasePr", { branch, repo, pr });
        return [{ key: `release-${index}`, icon: GitPullRequestArrow, tone: "text-muted-foreground", text: words }];
      }
      if (wait.on === "failed") return [{ key: `failed-${index}`, icon: CircleX, tone: "text-danger", text: t("failed", { criteria: ids(wait.criteria) }) }];
      if (wait.on === "acceptance") {
        const person = ids(wait.person);
        const all = Array.isArray(wait.criteria) ? wait.criteria.filter((id): id is string => typeof id === "string") : [];
        const unsigned = new Set(Array.isArray(wait.person) ? wait.person : []);
        const rest = all.filter((id) => !unsigned.has(id)).join(", ");
        return [
          ...(rest ? [{ key: `acceptance-${index}`, icon: CircleAlert, tone: "text-muted-foreground", text: t("acceptance", { criteria: rest }) }] : []),
          ...(person ? [{ key: `person-${index}`, icon: UserRound, tone: "text-attention", text: t("person", { criteria: person }) }] : []),
        ];
      }
      return [];
    });
}

/** The lines of what a use case waits on; null when it waits on nothing. */
export function WaitLines({ waits, testId = "delivery-waits" }: { waits: readonly Record<string, unknown>[] | undefined; testId?: string }): ReactNode {
  const lines = useWaits()(waits);
  if (lines.length === 0) return null;
  return (
    <ul className="flex min-w-0 flex-col gap-1" data-testid={testId}>
      {lines.map((line) => (
        <li key={line.key} className={`flex min-w-0 items-start gap-1.5 text-[13px] ${line.tone}`}>
          <line.icon className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
          <span className="min-w-0 [overflow-wrap:anywhere]">{line.text}</span>
        </li>
      ))}
    </ul>
  );
}

/**
 * On the page of a work item: the use cases of its chain that wait to count as delivered, each with what it waits on.
 * Only a use case that waits shows; a chain with none shows no card.
 */
export function ChainDelivery({ project, found }: { project: string; found: LoopItemChain }) {
  const t = useTranslations("loop.chain");
  const state = useHubQuery({ ...loopQuery(browserApi, project), refetchInterval: LOOP_REFRESH_MS });
  if (state.status !== "success") return null;
  const chain = new Set(found.chain.map((item) => item.id));
  const waiting = (state.data.delivering ?? []).filter((use) => use.item !== null && chain.has(use.item) && use.waiting_on.length > 0);
  if (waiting.length === 0) return null;
  return (
    <section aria-labelledby="chain-delivery-title" className="min-w-0 rounded-md border bg-card shadow-raised" data-testid="chain-delivery">
      <div className="flex min-h-12 items-center border-b px-4 py-2">
        <h2 id="chain-delivery-title" className="text-[15px] leading-[22px] font-semibold">
          {t("deliveryTitle")}
        </h2>
      </div>
      <ul className="divide-y">
        {waiting.map((use) => (
          <li key={`${use.document}-${use.code}`} className="flex min-w-0 flex-col gap-1.5 px-4 py-3" data-testid="chain-delivery-use-case" data-code={use.code}>
            <Identifier value={use.code} />
            <WaitLines waits={use.waiting_on} />
          </li>
        ))}
      </ul>
    </section>
  );
}
