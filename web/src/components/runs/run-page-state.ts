"use client";

import { useSearchParams } from "next/navigation";
import { useTranslations } from "next-intl";
import { useCallback, useEffect, useState } from "react";

import { useStatusText } from "@/components/status/status-badge";

import type { RunMove } from "./log-model";
import { CHAT_TAB, decisionAnchor, RUN_VIEW_PARAM } from "./queries";
import { SESSION_TABS, type SessionTab } from "./run-log";

export function useDescribeMove() {
  const t = useTranslations("runs.detail.log");
  const tState = useStatusText("run");
  return useCallback(
    (move: RunMove) => {
      const to = tState(move.to);
      const actor = move.actor === "worker" || move.actor === "owner" || move.actor === "reaper" ? t(`actor.${move.actor}`) : move.actor;
      const from = move.from ? tState(move.from) : null;
      const text = from ? (actor ? t("moveBy", { from, to, actor }) : t("move", { from, to })) : t("moveTo", { to });
      return move.reason ? t("moveReason", { move: text, reason: move.reason }) : text;
    },
    [t, tState],
  );
}

export function useSessionTab(offered: { terminal: boolean; browser: boolean }, first: SessionTab) {
  const params = useSearchParams();
  const asked = params.get(RUN_VIEW_PARAM) ?? (params.get("tab") === CHAT_TAB ? CHAT_TAB : null);
  const wanted: SessionTab | null = (SESSION_TABS as readonly string[]).includes(asked ?? "") ? (asked as SessionTab) : null;
  const [tab, setTab] = useState<SessionTab>(wanted === "log" || wanted === "trace" || wanted === "outputs" || (wanted === "chat" && first === "chat") ? wanted : first);
  const [applied, setApplied] = useState(false);
  if ((wanted === "terminal" || wanted === "browser") && offered[wanted] && !applied) {
    setApplied(true);
    setTab(wanted);
  }
  const choose = useCallback(
    (next: SessionTab) => {
      setTab(next);
      const url = new URL(window.location.href);
      url.searchParams.delete("tab");
      if (next === first) url.searchParams.delete(RUN_VIEW_PARAM);
      else url.searchParams.set(RUN_VIEW_PARAM, next);
      window.history.replaceState(window.history.state, "", `${url.pathname}${url.search}${url.hash}`);
    },
    [first],
  );
  return [tab, choose] as const;
}

export function useTraceScreen(setTab: (tab: SessionTab) => void, first: SessionTab) {
  const [screen, setScreen] = useState(false);
  useEffect(() => {
    const onPop = () => {
      const open = Boolean((window.history.state as { runScreen?: boolean } | null)?.runScreen);
      setScreen(open);
      if (!open) setTab(first);
    };
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, [setTab, first]);
  const open = useCallback(
    (tab: SessionTab) => {
      setTab(tab);
      setScreen(true);
      window.history.pushState({ ...window.history.state, runScreen: true }, "", window.location.href);
      window.scrollTo(0, 0);
    },
    [setTab],
  );
  const close = useCallback(() => {
    if ((window.history.state as { runScreen?: boolean } | null)?.runScreen) window.history.back();
    else {
      setScreen(false);
      setTab(first);
    }
  }, [setTab, first]);
  return [screen, open, close] as const;
}

const reducedMotion = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;

export function useShowSession(cardId: string, mobile: boolean, setTab: (tab: SessionTab) => void, openScreen: (tab: SessionTab) => void) {
  return useCallback(
    (tab: SessionTab) => {
      if (mobile) {
        openScreen(tab);
        return;
      }
      setTab(tab);
      const card = document.getElementById(cardId);
      card?.scrollIntoView({ block: "start", behavior: reducedMotion() ? "auto" : "smooth" });
      card?.querySelector<HTMLElement>(`[data-testid="run-tab-${tab}"]`)?.focus({ preventScroll: true });
    },
    [cardId, mobile, setTab, openScreen],
  );
}

export function useShowDecision(setTab: (tab: SessionTab) => void) {
  return useCallback(
    (id: number) => {
      setTab("chat");
      requestAnimationFrame(() =>
        requestAnimationFrame(() => {
          const card = document.getElementById(decisionAnchor(id));
          card?.scrollIntoView({ block: "center", behavior: reducedMotion() ? "auto" : "smooth" });
          card?.focus({ preventScroll: true });
        }),
      );
    },
    [setTab],
  );
}

export const AGENT_TABS = ["brief", "activity", "result"] as const;
export type AgentTab = (typeof AGENT_TABS)[number];
export const AGENT_PARAM = "agent";
const AGENT_TAB_PARAM = "tab";

type Profile = { agent: string | null; tab: AgentTab | null };

function profileOf(search: URLSearchParams | { get: (key: string) => string | null }): Profile {
  const agent = search.get(AGENT_PARAM)?.trim() || null;
  const tab = search.get(AGENT_TAB_PARAM);
  return { agent, tab: agent && (AGENT_TABS as readonly string[]).includes(tab ?? "") ? (tab as AgentTab) : null };
}

function writeProfile(next: Profile, push: boolean) {
  const url = new URL(window.location.href);
  if (next.agent) url.searchParams.set(AGENT_PARAM, next.agent);
  else url.searchParams.delete(AGENT_PARAM);
  if (next.agent && next.tab) url.searchParams.set(AGENT_TAB_PARAM, next.tab);
  else if (AGENT_TABS.includes(url.searchParams.get(AGENT_TAB_PARAM) as AgentTab)) url.searchParams.delete(AGENT_TAB_PARAM);
  const href = `${url.pathname}${url.search}${url.hash}`;
  if (push) window.history.pushState({ ...window.history.state, runAgent: next.agent }, "", href);
  else window.history.replaceState(window.history.state, "", href);
}

export function useAgentProfile() {
  const params = useSearchParams();
  const [profile, setProfile] = useState<Profile>(() => profileOf(params));
  useEffect(() => {
    const onPop = () => setProfile(profileOf(new URL(window.location.href).searchParams));
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);
  const open = useCallback((agent: string, tab: AgentTab | null = null) => {
    const next = { agent, tab };
    setProfile(next);
    writeProfile(next, true);
  }, []);
  const setTab = useCallback((tab: AgentTab) => {
    setProfile((previous) => {
      const next = { ...previous, tab };
      writeProfile(next, false);
      return next;
    });
  }, []);
  const close = useCallback(() => {
    if ((window.history.state as { runAgent?: string | null } | null)?.runAgent) {
      window.history.back();
      return;
    }
    const next = { agent: null, tab: null };
    setProfile(next);
    writeProfile(next, false);
  }, []);
  return { ...profile, open, setTab, close };
}
