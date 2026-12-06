"use client";

import { useQuery } from "@tanstack/react-query";
import { type RefObject, useEffect } from "react";

import { browserApi } from "@/lib/api/browser";

import { useInboxViewer } from "./hooks";
import { decisionQuery, locateDecisionQuery } from "./queries";

export type DecisionTarget = {
  id: number;
  project: string | null;
  parksAt?: string | null;
};

export function useTargetDecision(
  target: DecisionTarget,
  headingRef: RefObject<HTMLHeadingElement | null>,
  contentRef: RefObject<HTMLDivElement | null>,
) {
  const viewer = useInboxViewer();
  const located = useQuery({
    ...locateDecisionQuery(browserApi, target.id, viewer.projects),
    enabled: target.project === null && viewer.login !== null,
  });
  const project = target.project ?? located.data?.project ?? null;
  const decision = useQuery({
    ...decisionQuery(browserApi, project ?? "-", target.id),
    enabled: project !== null,
    initialData: located.data && located.data.project === project ? located.data.decision : undefined,
  });
  const loaded = decision.data !== undefined;
  useEffect(() => {
    if (!loaded) return;
    const active = document.activeElement;
    if (active === null || active === document.body || active === contentRef.current) headingRef.current?.focus();
  }, [loaded, headingRef, contentRef]);

  const notFound =
    (target.project === null && located.isSuccess && located.data === null) ||
    (decision.isError && decision.error.info.status === 404) ||
    (target.project === null && viewer.login !== null && viewer.projects.length === 0);
  const error = decision.isError ? decision.error : located.isError ? located.error : null;
  const retry = () => void (decision.isError ? decision.refetch() : located.refetch());
  return { project, decision, notFound, error, retry };
}
