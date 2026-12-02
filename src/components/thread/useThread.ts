"use client";

import { EventType, type AGUIEvent } from "@ag-ui/core";
import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "@/components/create/api";
import { streamWhileVisible } from "@/components/ui/visibleStream";
import type { View } from "@/components/create/types";
import { emptyThread, reduceThread, type SignoffSummary, type ThreadView } from "@/lib/thread/timeline";
import type { Level } from "@/lib/review/config";

/** The tool calls after which what the desk reads from the tables changed: a saved step, a version, a signature. */
const DESK_TOOLS = new Set(["step_saved", "angle_options", "angle_choice", "angle_score", "artifact_version", "signoff", "dlp_send"]);

/**
 * The campaign thread on its AG-UI stream: the whole log from the start (`?after=0`), then each new event as it
 * comes. EventSource reconnects by itself with Last-Event-ID, so a dropped connection gets exactly what it missed.
 * `changed` counts the events after which the campaign's tables changed, for the views that read them.
 */
export function useThread(campaign: string) {
  const [view, setView] = useState<ThreadView>(emptyThread);
  const [live, setLive] = useState(false);
  const [changed, setChanged] = useState(0);
  useEffect(() => {
    setView(emptyThread());
    let last = 0;
    // A hidden tab lets go of its stream; shown again, it reads on after the last event it has.
    return streamWhileVisible(
      () => {
        const source = new EventSource(`/api/campaigns/${campaign}/thread/stream?after=${last}`);
        source.onopen = () => setLive(true);
        source.onerror = () => setLive(false);
        source.onmessage = (m: MessageEvent<string>) => {
          let event: AGUIEvent;
          try {
            event = JSON.parse(m.data) as AGUIEvent;
          } catch {
            return;
          }
          const seq = Number(m.lastEventId) || 0;
          if (seq > last) last = seq;
          setView((v) => (seq && seq <= v.seq ? v : reduceThread(v, seq, event)));
          if (
            (event.type === EventType.TOOL_CALL_START && DESK_TOOLS.has(event.toolCallName)) ||
            event.type === EventType.STEP_FINISHED ||
            event.type === EventType.RUN_FINISHED
          ) {
            setChanged((n) => n + 1);
          }
        };
        return source;
      },
      { onReopen: () => setChanged((n) => n + 1) },
    );
  }, [campaign]);
  return { view, live, changed };
}

type Role = "viewer" | "member" | "team_lead" | "creative_director" | "cmo";
const RANK: Record<Role, number> = { viewer: 0, member: 1, team_lead: 2, creative_director: 3, cmo: 4 };
export const atLeast = (role: Role, needed: Role) => RANK[role] >= RANK[needed];

export interface GateView {
  key: string;
  label: string;
  passed: boolean;
  detail: string;
  kind?: "check" | "judgement";
  judgement?: { state: "ask" | "confirm" | "done"; score: number | null; agentPassed: boolean | null; reason: string | null };
}

export interface ReviewView {
  heads: { id: string; format: string; version: number }[];
  headIds: string[];
  gates: GateView[];
  gatesPassed: boolean;
  role: Role;
  names: Record<string, string>;
  me: string | null;
  /** Whether the viewer may sign the level the sign-off waits on: the server decides, from the chain. */
  canSign: boolean;
  /** The chain and the gates of the campaign, and where each came from. */
  config: { chain: Level[]; gates: string[]; source: { chain: "campaign" | "space" | "default"; gates: "campaign" | "space" | "default" } };
  signoff: {
    status: "open" | "approved" | "returned";
    round: number;
    next: string | null;
    chain: Level[];
    signed: { tier: string; label?: string | null; decision: string; note?: string | null; actorId: string }[];
    reason?: string | null;
  };
}

/** The level of the chain a key names, or null. */
export const levelOf = (r: ReviewView, key: string | null) => (key ? (r.signoff.chain.find((l) => l.key === key) ?? null) : null);

/** What the thread's waiting cards need of the sign-off. */
export function signoffSummary(r: ReviewView | null): SignoffSummary | null {
  if (!r) return null;
  const s = r.signoff;
  const level = levelOf(r, s.next);
  const last = s.chain.length > 0 && s.next === s.chain[s.chain.length - 1]!.key;
  return {
    status: s.status,
    next: s.next,
    nextLabel: level?.label ?? s.next,
    last,
    canSign: s.status === "open" && s.next !== null && r.canSign,
    heads: r.heads.length,
  };
}

/**
 * The campaign as its tables hold it (steps, versions, pins) and its review, read again whenever the thread says
 * they changed. A failed read keeps what was shown and says why.
 */
export function useCampaign(campaign: string, changed: number) {
  const [data, setData] = useState<(View) | null>(null);
  const [review, setReview] = useState<ReviewView | null>(null);
  const [error, setError] = useState("");
  const busy = useRef(false);
  const again = useRef(false);
  const load = useCallback(async (): Promise<void> => {
    if (busy.current) {
      again.current = true;
      return;
    }
    busy.current = true;
    try {
      const [v, r] = await Promise.all([
        api<View>(`/api/campaigns/${campaign}`),
        api<ReviewView>(`/api/campaigns/${campaign}/review`).catch(() => null),
      ]);
      setData(v);
      setReview(r);
      setError("");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      busy.current = false;
    }
    if (again.current) {
      again.current = false;
      await load();
    }
  }, [campaign]);
  useEffect(() => {
    void load();
  }, [load, changed]);
  return { data, review, setReview, error, reload: load };
}
